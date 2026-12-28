"""가짜 IMAP 서버로 읽기 동작을 확인한다. 실제 계정이나 네트워크는 쓰지 않는다."""

import base64
import contextlib
import imaplib
import io
import re
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from rich.console import Console

from bizmeka_mail_mcp import account, attachments, cli, reader, ui
from bizmeka_mail_mcp.errors import LoginRejected, MailError


def cp949(text, label):
    return f"=?{label}?B?{base64.b64encode(text.encode('cp949')).decode()}?="


MAILS = {
    1: (
        f"From: {cp949('홍길동', 'ks_c_5601-1987')} <a@example.com>\r\n"
        f"To: me@example.com\r\nSubject: {cp949('쿠폰 펲 안내', 'euc-kr')}\r\n"
        "Date: Mon, 28 Dec 2026 09:00:00 +0900\r\nMIME-Version: 1.0\r\n"
        "Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\n"
        "Content-Type: text/html; charset=euc-kr\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
        "<style>x{}</style><p>안녕하세요</p><p>펲 확인</p>\r\n--B\r\n"
        "Content-Type: application/pdf\r\n"
        'Content-Disposition: attachment; filename="a.pdf"\r\n\r\nxx\r\n--B--\r\n'
    ).encode("cp949"),
    2: (
        b"From: b@example.com\r\nTo: me@example.com\r\nSubject: " + "날것 한글".encode("cp949")
        + b"\r\nDate: Mon, 28 Dec 2026 10:00:00 +0900\r\nMessage-ID: <two@example.com>\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n" + "본문".encode()
    ),
}

SENT = {
    7: (
        b"From: me@example.com\r\nTo: b@example.com\r\nSubject: RE: hi\r\n"
        b"Date: Mon, 28 Dec 2026 11:00:00 +0900\r\nMessage-ID: <seven@example.com>\r\n"
        b"In-Reply-To: <two@example.com>\r\n\r\nok"
    ),
}


class FakeImap(socketserver.StreamRequestHandler):
    log = []
    search_mode = "ok"  # ok | bad(문자셋 거부) | empty(한글을 못 찾음)

    def send(self, data):
        self.wfile.write(data)
        self.wfile.flush()

    def handle(self):
        self.send(b"* OK ready\r\n")
        while line := self.rfile.readline():
            tag, cmd = line.rstrip(b"\r\n").split(b" ", 1)
            literal = None
            if cmd.startswith(b"AUTHENTICATE"):
                self.send(b"+ \r\n")
                literal = base64.b64decode(self.rfile.readline())
            elif size := re.search(rb"\{(\d+)\}$", cmd):
                self.send(b"+ go\r\n")
                literal = self.rfile.read(int(size[1]))
                self.rfile.readline()
            self.log.append((cmd, literal))
            if cmd.startswith(b"LOGOUT"):
                self.send(b"* BYE\r\n")  # 비즈메카처럼 완료 응답 없이 끊는다
                return
            if b"SEARCH" in cmd and literal and self.search_mode == "bad":
                self.send(tag + b" BAD charset\r\n")
                continue
            self.reply(cmd, literal)
            self.send(tag + b" OK done\r\n")

    def reply(self, cmd, literal):
        mails = SENT if getattr(self, "box", b"") == b'"Sent"' else MAILS
        if cmd.startswith(b"CAPABILITY"):
            self.send(b"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n")
        elif cmd.startswith(b"LIST"):
            name = reader.encode_utf7("개인 & 메일함").encode()
            self.send(b'* LIST () "/" "Inbox"\r\n* LIST () "/" "' + name + b'"\r\n'
                      b'* LIST (\\Noselect) "/" "x"\r\n* LIST (\\Sent) "/" "Sent"\r\n'
                      b'* LIST (\\Drafts) "/" "Drafts"\r\n')
        elif cmd.startswith(b"STATUS"):
            self.send(b'* STATUS "INBOX" (MESSAGES 2 UNSEEN 1)\r\n')
        elif cmd.startswith(b"EXAMINE"):
            self.box = cmd.split(b" ", 1)[1]
            self.send(b"* 2 EXISTS\r\n* OK [UIDVALIDITY 1] ok\r\n")
        elif b"SEARCH" in cmd:
            found = b"".join(b" %d" % u for u in mails) if not literal else b" 1" if self.search_mode == "ok" else b""
            self.send(b"* SEARCH" + found + b"\r\n")
        elif b"FETCH" in cmd:
            for uid in map(int, re.search(rb"FETCH ([\d,]+)", cmd)[1].split(b",")):
                if uid in mails and b"BODY" not in cmd:
                    self.send(b"* 1 FETCH (UID %d FLAGS (\\Seen))\r\n" % uid)
                elif uid in mails:
                    self.fetch(uid, mails[uid], b"HEADER" in cmd)

    def fetch(self, uid, raw, header_only):
        n = b"%d" % uid
        if not header_only:
            self.send(b"* " + n + b" FETCH (UID " + n + b" BODY[] {%d}\r\n" % len(raw) + raw + b")\r\n")
            return
        head = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
        body = b"BODY[HEADER.FIELDS (FROM)] {%d}\r\n" % len(head) + head
        if uid == 1:  # 메타데이터가 본문 앞에 오는 서버와 뒤에 오는 서버 모두 확인
            self.send(b"* 1 FETCH (UID 1 FLAGS (\\Seen) RFC822.SIZE 2048 " + body + b")\r\n")
        else:
            self.send(b"* 2 FETCH (" + body + b" UID " + n + b" FLAGS () RFC822.SIZE 1024)\r\n")


class ReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeImap)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeImap.log.clear()
        FakeImap.search_mode = "ok"
        reader._header_cache.clear()
        self.acc = account.Account(
            "127.0.0.1", self.server.server_address[1], "u@example.com", "pw1")
        plain = lambda host, port, ssl_context, timeout: imaplib.IMAP4(host, port, timeout=5)
        for p in (mock.patch.object(account, "load", lambda: self.acc),
                  mock.patch.object(reader.imaplib, "IMAP4_SSL", plain)):
            p.start()
            self.addCleanup(p.stop)

    def commands(self, word):
        return [x for x in FakeImap.log if word in x[0]]

    def test_folders(self):
        rows = reader.folders()
        self.assertEqual([r["name"] for r in rows], ["INBOX", "개인 & 메일함", "Sent", "Drafts"])
        self.assertEqual((rows[0]["messages"], rows[0]["unread"]), (2, 1))

    def test_list_newest_first_with_korean_headers(self):
        rows = reader.find()["messages"]
        self.assertEqual([(r["uid"], r["unread"], r["size_kb"]) for r in rows],
                         [(2, True, 1.0), (1, False, 2.0)])
        self.assertEqual([r["subject"] for r in rows], ["날것 한글", "쿠폰 펲 안내"])
        self.assertEqual(rows[1]["from"], "홍길동 <a@example.com>")

    def test_korean_search(self):
        result = reader.find("개인 & 메일함", "쿠폰", since="2026-12-01")
        cmd, literal = self.commands(b"SEARCH")[0]
        self.assertEqual(literal, "쿠폰".encode())
        self.assertIn(b"SINCE 01-Dec-2026 SUBJECT", cmd)
        self.assertEqual(result["total"], 1)

    def test_search_fallback(self):
        for mode in ("bad", "empty"):
            with self.subTest(mode):
                FakeImap.search_mode = mode
                result = reader.find(query="쿠폰")
                self.assertEqual([r["uid"] for r in result["messages"]], [1])
                self.assertIn("note", result)

    def test_body_search(self):
        FakeImap.search_mode = "empty"
        for field, query, uids in (("body", "펲 확인", [1]), ("body", "쿠폰", []),
                                   ("all", "쿠폰", [1]), ("all", "본문", [2])):
            with self.subTest(field=field, query=query):
                rows = reader.find(query=query, field=field)["messages"]
                self.assertEqual([r["uid"] for r in rows], uids)
        self.assertIn("펲 확인", reader.find(query="펲", field="body")["messages"][0]["snippet"])

    def test_headers_fetched_once_but_flags_refreshed(self):
        self.assertTrue(reader.find()["messages"][0]["unread"])
        FakeImap.log.clear()
        self.assertFalse(reader.find()["messages"][0]["unread"])
        self.assertEqual(self.commands(b"HEADER"), [])

    def test_thread_joins_received_and_sent(self):
        for uid, folder in ((2, "INBOX"), (7, "Sent")):
            with self.subTest(folder):
                rows = reader.thread(uid, folder)["messages"]
                self.assertEqual([(r["folder"], r["uid"]) for r in rows], [("INBOX", 2), ("Sent", 7)])
        self.assertIn(b"SINCE 28-Nov-2026 BEFORE 28-Jan-2027", self.commands(b"SEARCH")[0][0])
        self.assertEqual(reader.thread(1)["total"], 1)
        with self.assertRaises(MailError):
            reader.thread(99)
        self.assertFalse(any(k.startswith("_") for k in rows[0]))

    def saved_draft(self):
        (cmd, raw), = self.commands(b"APPEND")
        self.assertTrue(cmd.startswith(b'APPEND "Drafts" (\\Draft \\Seen)'), cmd)
        return reader.parse(raw)

    def test_new_draft(self):
        reader.save_draft("안녕하세요", to="김하늘 <k@example.com>", subject="견적 문의", cc="c@example.com")
        msg = self.saved_draft()
        self.assertEqual((msg["To"].addresses[0].display_name, msg["Subject"], msg["Cc"], msg["From"]),
                         ("김하늘", "견적 문의", "c@example.com", "u@example.com"))
        self.assertEqual(reader.body_and_attachments(msg)[0], "안녕하세요")
        self.assertIn("@example.com>", msg["Message-ID"])

    def test_reply_draft_links_and_quotes_original(self):
        reader.save_draft("확인했습니다", reply_to_uid=2)
        msg = self.saved_draft()
        self.assertEqual((msg["To"], msg["Subject"], msg["In-Reply-To"]),
                         ("b@example.com", "RE: 날것 한글", "<two@example.com>"))
        text = reader.body_and_attachments(msg)[0]
        self.assertTrue(text.startswith("확인했습니다") and text.endswith("본문"), text)

    def test_draft_rejects_header_injection(self):
        for args in ({"to": "a@example.com\r\nBcc: x@example.com"}, {"subject": "a\nBcc: x@example.com"}):
            with self.subTest(args), self.assertRaises(MailError):
                reader.save_draft("x", **args)
        self.assertEqual(self.commands(b"APPEND"), [])

    def test_read(self):
        msg = reader.read(1)
        self.assertEqual(msg["body"], "안녕하세요\n펲 확인")
        self.assertEqual([(a["index"], a["name"]) for a in msg["attachments"]], [(1, "a.pdf")])
        self.assertEqual(reader.read(2)["body"], "본문")
        with self.assertRaises(MailError):
            reader.read(99)

    def test_save_attachment(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(attachments, "SAVE_DIR", Path(d) / "x"):
            saved = Path(reader.save_attachment(1, 1)["path"])
            self.assertEqual((saved.name, saved.read_bytes()), ("a.pdf", b"xx"))
            for index in (0, 2):
                with self.assertRaises(MailError):
                    reader.save_attachment(1, index)

    def test_never_changes_mailbox(self):
        reader.find(query="쿠폰")
        reader.read(1)
        reader.find(query="없는말", field="all")
        reader.thread(1)
        reader.folders()
        with mock.patch.object(attachments, "save"):
            reader.save_attachment(1, 1)
        sent = b" ".join(cmd for cmd, _ in FakeImap.log)
        self.assertIn(b"EXAMINE", sent)
        for word in (b"SELECT", b"STORE", b"EXPUNGE", b"MOVE", b"COPY", b"APPEND", b" BODY[", b"(BODY["):
            self.assertNotIn(word, sent)

    def test_login_tries_one_method(self):
        reader.close(reader.login(self.acc))
        self.assertEqual((len(self.commands(b"LOGIN")), len(self.commands(b"AUTHENTICATE"))), (1, 0))
        FakeImap.log.clear()
        self.acc.password = "비번1"
        reader.close(reader.login(self.acc))
        self.assertEqual(self.commands(b"LOGIN "), [])
        self.assertEqual(self.commands(b"AUTHENTICATE")[0][1], "\0u@example.com\0비번1".encode())


class AttachmentTest(unittest.TestCase):
    def test_korean_names(self):
        encoded = cp949("견적 펲.xlsx", "euc-kr")
        headers = (
            f'filename="{encoded}"'.encode(),
            b"filename*=UTF-8''%EA%B2%AC%EC%A0%81%20%ED%8E%B2.xlsx",
            'filename="견적 펲.xlsx"'.encode("cp949"),
            'filename="견적 펲.xlsx"'.encode(),
        )
        for value in headers:
            with self.subTest(value):
                raw = (b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\n"
                       b"Content-Type: application/octet-stream\r\nContent-Disposition: attachment; "
                       + value + b"\r\n\r\nxx\r\n--B--\r\n")
                _, files = reader.body_and_attachments(reader.parse(raw))
                self.assertEqual([name for name, _ in files], ["견적 펲.xlsx"])

    def test_unsafe_names_stay_in_folder(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(attachments, "SAVE_DIR", Path(d)):
            for name in ("../../a.txt", "C:\\x\\b.txt", "..", "nul.txt", "a:b.txt", "긴" * 300 + ".pdf"):
                with self.subTest(name[:20]):
                    path = attachments.save(name, b"1")
                    self.assertEqual(path.parent, Path(d))
                    self.assertTrue(path.is_file())

    def test_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(attachments, "SAVE_DIR", Path(d)):
            paths = [attachments.save("a.txt", c) for c in (b"1", b"2")]
            self.assertEqual([p.name for p in paths], ["a.txt", "a (2).txt"])
            self.assertEqual([p.read_bytes() for p in paths], [b"1", b"2"])

    def test_blocks_executables(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(attachments, "SAVE_DIR", Path(d)):
            for name in ("a.exe", "견적서.pdf.JS", "a.bat. ", "a.lnk"):
                with self.subTest(name), self.assertRaises(MailError):
                    attachments.save(name, b"1")
            self.assertEqual(list(Path(d).iterdir()), [])


class SetupTest(unittest.TestCase):
    def run_setup(self, password, login=None, user="u@example.com"):
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp949")  # 이모지를 못 쓰는 환경
        with mock.patch("builtins.input", return_value=user), \
                mock.patch.object(ui, "read_password", return_value=password), \
                mock.patch.object(reader, "login", login or mock.Mock()) as login, \
                mock.patch.object(reader, "close"), \
                mock.patch.object(account, "save") as save, \
                contextlib.redirect_stdout(out):
            code = cli.main(["setup", "--host", "imap.example.com"])
        out.flush()
        if password:
            self.assertNotIn(password, out.buffer.getvalue().decode("cp949"))
        return code, login, save

    def test_success_saves_custom_host(self):
        code, _, save = self.run_setup("abc123")
        self.assertEqual((code, save.call_args[0][0].host), (0, "imap.example.com"))

    def test_incomplete_input_never_reaches_server(self):
        for password, user in (("", "u@example.com"), ("abc123", "u")):
            with self.subTest(user=user):
                code, login, save = self.run_setup(password, user=user)
                self.assertEqual((code, login.called, save.called), (1, False, False))

    def test_failed_login_is_not_saved(self):
        for error in (LoginRejected("거부"), MailError("연결 실패")):
            with self.subTest(error):
                code, _, save = self.run_setup("abc123", mock.Mock(side_effect=error))
                self.assertEqual((code, save.called), (1, False))


class PasswordInputTest(unittest.TestCase):
    def read(self, keys, clipboard=""):
        console = Console(file=io.StringIO())
        with mock.patch.object(ui.msvcrt, "getwch", side_effect=list(keys)), \
                mock.patch.object(ui, "clipboard_text", return_value=clipboard):
            return ui.read_password(console), console.file.getvalue()

    def test_masks_and_edits(self):
        password, shown = self.read("ab\bc\xe0Kd\r")
        self.assertEqual(password, "acd")
        self.assertEqual(shown, "••\b \b••\n")

    def test_ctrl_v_pastes_clipboard(self):
        password, shown = self.read("\x16\r", "pw12\r\n")
        self.assertEqual((password, shown), ("pw12", "••••\n"))

    def test_ctrl_c_cancels(self):
        with self.assertRaises(KeyboardInterrupt):
            self.read("ab\x03")


class AccountTest(unittest.TestCase):
    def test_roundtrip(self):
        with mock.patch.object(account, "TARGET", "bizmeka-mail-mcp:selftest"):
            acc = account.Account("imap.example.com", 993, "t@example.com", "가짜Pw!1")
            account.save(acc)
            try:
                self.assertEqual(account.load(), acc)
            finally:
                self.assertTrue(account.delete())
            self.assertFalse(account.delete())
            with self.assertRaises(MailError):
                account.load()
        self.assertNotIn("가짜Pw!1", repr(acc))


if __name__ == "__main__":
    unittest.main()
