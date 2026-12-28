"""읽기 전용 IMAP 접근.

메일함은 항상 EXAMINE(읽기 전용)으로 열고 BODY.PEEK 으로만 읽는다.
따라서 읽음 표시가 바뀌지 않으며, 삭제/이동/발송 기능은 없다.
"""

import base64
import email
import email.policy
import imaplib
import re
import ssl
from contextlib import contextmanager
from datetime import date
from html.parser import HTMLParser

from . import account, attachments
from .errors import LoginRejected, MailError

TIMEOUT = 30
FALLBACK_SCAN = 1000  # 서버가 못 찾을 때 헤더를 직접 비교할 최근 메일 수
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
HEADER_ITEMS = "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE)])"


# --- 연결 -----------------------------------------------------------------

def login(acc):
    try:
        conn = imaplib.IMAP4_SSL(
            acc.host, acc.port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)
    except OSError as e:
        raise MailError(f"메일 서버에 연결하지 못했습니다: {e}") from e
    try:
        # 실패 횟수 잠금을 피하려고 한 번에 한 가지 방식만 시도한다.
        if acc.password.isascii():
            conn.login(acc.user, acc.password)
        else:  # LOGIN 명령은 비ASCII 비밀번호를 보내지 못한다
            token = f"\0{acc.user}\0{acc.password}".encode()
            conn.authenticate("PLAIN", lambda _: token)
    except imaplib.IMAP4.error as e:
        conn.shutdown()
        raise LoginRejected(f"메일 서버가 로그인을 거부했습니다: {e}") from None
    except OSError as e:
        conn.shutdown()
        raise MailError(f"로그인 중 연결이 끊겼습니다: {e}") from e
    return conn


def close(conn):
    try:
        conn.logout()
    except (imaplib.IMAP4.error, OSError):
        pass  # 비즈메카 서버는 LOGOUT 응답을 마치기 전에 연결을 끊기도 한다


@contextmanager
def session(folder=None):
    conn = login(account.load())
    try:
        if folder is not None:
            typ, data = conn.select(quote(encode_utf7(folder)), readonly=True)
            if typ != "OK":
                raise MailError(f"메일함을 열 수 없습니다: {folder} ({data!r})")
        yield conn
    except (imaplib.IMAP4.error, OSError) as e:
        raise MailError(f"메일 서버 오류: {e}") from e
    finally:
        close(conn)


def quote(s):
    if "\r" in s or "\n" in s:
        raise MailError("메일함 이름에 줄바꿈을 쓸 수 없습니다.")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# --- 메일함 이름 (IMAP modified UTF-7) ------------------------------------

def encode_utf7(s):
    def enc(m):
        if m.group() == "&":
            return "&-"
        b = base64.b64encode(m.group().encode("utf-16-be")).decode()
        return "&" + b.rstrip("=").replace("/", ",") + "-"
    return re.sub(r"&|[^\x20-\x7e]+", enc, s)


def decode_utf7(s):
    def dec(m):
        if not m.group(1):
            return "&"
        b = m.group(1).replace(",", "/")
        return base64.b64decode(b + "=" * (-len(b) % 4)).decode("utf-16-be")
    return re.sub(r"&([^-]*)-", dec, s)


# --- 메일 해석 ------------------------------------------------------------

def parse(raw):
    # euc-kr 로 표시됐지만 실제로는 cp949 인 한국 메일이 많다.
    raw = re.sub(rb"=\?(?:ks_c_5601-1987|euc-kr)\?", b"=?cp949?", raw, flags=re.I)
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not head.isascii():  # 인코딩 없이 한글이 그대로 들어간 헤더
        try:
            text = head.decode("utf-8")
        except UnicodeDecodeError:
            text = head.decode("cp949", "replace")
        lines = []
        for line in text.split("\r\n"):
            if not line.isascii():
                pre, name_sep, val = line.partition(":")
                if not name_sep or line[0] in " \t":
                    pre, name_sep, val = "", "", line
                val = re.sub(
                    r"[^\x00-\x7f]+(?:[ \t]+[^\x00-\x7f]+)*",
                    lambda m: "=?utf-8?b?" + base64.b64encode(m.group().encode()).decode() + "?=",
                    val)
                line = pre + name_sep + val
            lines.append(line)
        head = "\r\n".join(lines).encode("ascii", "replace")
    return email.message_from_bytes(head + sep + body, policy=email.policy.default)


def header(msg, name):
    try:
        return re.sub(r"\s+", " ", str(msg[name] or "")).strip()
    except Exception:  # 형식이 깨진 헤더 하나 때문에 목록 전체가 실패하지 않게 한다
        return "(해석할 수 없는 헤더)"


class _Text(HTMLParser):
    BREAKS = {"br", "p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BREAKS:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    lines = [re.sub(r"[ \xa0]+", " ", x).strip() for x in "".join(p.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def part_text(part):
    data = part.get_payload(decode=True) or b""
    charset = (part.get_content_charset() or "utf-8").lower()
    if charset in ("ks_c_5601-1987", "euc-kr", "euc_kr"):
        charset = "cp949"
    try:
        return data.decode(charset, "replace")
    except LookupError:
        return data.decode("utf-8", "replace")


def part_name(part):
    # 인코딩 표시 없이 한글을 그대로 넣은 헤더는 email 모듈이 글자를 버리므로 직접 읽는다.
    for key, value in part.raw_items():
        if key.lower() in ("content-disposition", "content-type") and not value.isascii():
            raw = value.encode("utf-8", "surrogateescape")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp949", "replace")
            if m := re.search(r'name="?([^";\r\n]+)', text):
                return m[1].strip()
    return part.get_filename()


def body_and_attachments(msg):
    """본문 텍스트와 [(이름, 첨부 part)] 를 돌려준다."""
    plain, html, files = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = part_name(part)
        ctype = part.get_content_type()
        if name or part.get_content_disposition() == "attachment":
            files.append((name or f"이름 없음.{part.get_content_subtype()}", part))
        elif ctype == "text/plain":
            plain.append(part_text(part))
        elif ctype == "text/html":
            html.append(part_text(part))
    text = "\n".join(plain).strip()
    if not text:
        text = html_to_text("\n".join(html))
    return text, files


# --- 조회 -----------------------------------------------------------------

def folders():
    with session() as conn:
        typ, data = conn.list()
        if typ != "OK":
            raise MailError("메일함 목록을 가져오지 못했습니다.")
    names = []
    for item in data:
        if isinstance(item, tuple):  # 이름이 literal 로 온 경우
            raw = item[1].decode("ascii", "replace")
        elif item:
            m = re.match(rb'\([^)]*\) (?:"(?:\\.|[^"])*"|NIL) (.+)$', item)
            if not m:
                continue
            raw = m.group(1).decode("ascii", "replace").strip()
            if raw.startswith('"'):
                raw = re.sub(r"\\(.)", r"\1", raw[1:-1])
        else:
            continue
        names.append(decode_utf7(raw))
    return names


def imap_date(s):
    try:
        d = date.fromisoformat(s)
    except ValueError:
        raise MailError(f"날짜는 YYYY-MM-DD 형식이어야 합니다: {s}") from None
    return f"{d.day:02d}-{MONTHS[d.month - 1]}-{d.year}"


def _uids(conn, criteria, literal=None):
    args = ["SEARCH"]
    if literal is not None:
        args += ["CHARSET", "UTF-8"]
        conn.literal = literal
    typ, data = conn.uid(*args, *criteria)
    if typ != "OK":
        raise imaplib.IMAP4.error(f"SEARCH 실패: {data!r}")
    return sorted(int(x) for x in b" ".join(d for d in data if d).split())


def _headers(conn, uids):
    """UID 목록의 헤더 요약을 최신순으로 돌려준다."""
    if not uids:
        return []
    typ, data = conn.uid("FETCH", ",".join(map(str, uids)), HEADER_ITEMS)
    if typ != "OK":
        raise MailError("메일 목록을 가져오지 못했습니다.")
    rows = []
    for i, item in enumerate(data):
        if not isinstance(item, tuple):
            continue
        # UID/FLAGS 는 literal 앞이나 뒤 어느 쪽에든 올 수 있다.
        tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        meta = item[0] + b" " + tail
        uid = re.search(rb"UID (\d+)", meta)
        if not uid:
            continue
        flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
        size = re.search(rb"RFC822\.SIZE (\d+)", meta)
        msg = parse(item[1])
        rows.append({
            "uid": int(uid.group(1)),
            "date": header(msg, "Date"),
            "from": header(msg, "From"),
            "to": header(msg, "To"),
            "subject": header(msg, "Subject"),
            "unread": b"\\Seen" not in (flags.group(1) if flags else b""),
            "size_kb": round(int(size.group(1)) / 1024, 1) if size else None,
        })
    return sorted(rows, key=lambda r: -r["uid"])


def find(folder="INBOX", query="", field="subject", since="", before="",
         unread_only=False, limit=20):
    limit = max(1, min(limit, 100))
    keys = {"subject": "SUBJECT", "from": "FROM", "to": "TO", "all": "TEXT"}
    if field not in keys:
        raise MailError(f"field 는 {', '.join(keys)} 중 하나여야 합니다.")
    criteria = []
    if since:
        criteria += ["SINCE", imap_date(since)]
    if before:
        criteria += ["BEFORE", imap_date(before)]
    if unread_only:
        criteria.append("UNSEEN")

    with session(folder) as conn:
        if not query:
            uids = _uids(conn, criteria or ["ALL"])
            return {"total": len(uids), "messages": _headers(conn, uids[-limit:])}

        try:
            uids = _uids(conn, criteria + [keys[field]], query.encode())
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            uids = []
        if uids:
            return {"total": len(uids), "messages": _headers(conn, uids[-limit:])}

        # 비즈메카는 SUBJECT/TEXT 검색에 항상 0건을 돌려주므로 헤더를 직접 비교한다.
        recent = _uids(conn, criteria or ["ALL"])[-FALLBACK_SCAN:]
        rows = _headers(conn, recent)
        cols = ["subject", "from", "to"] if field == "all" else [field]
        q = query.casefold()
        hits = [r for r in rows if any(q in r[c].casefold() for c in cols)]
        return {
            "total": len(hits),
            "messages": hits[:limit],
            "note": f"서버 검색 결과가 없어 최근 {len(recent)}통의 "
                    f"{'/'.join(cols)}만 직접 비교했습니다. 본문은 확인하지 못했습니다.",
        }


def _content(part):
    return part.get_payload(decode=True) or b""


def _message(uid, folder):
    with session(folder) as conn:
        typ, data = conn.uid("FETCH", str(int(uid)), "(BODY.PEEK[])")
    raw = next((d[1] for d in data if isinstance(d, tuple)), None)
    if typ != "OK" or raw is None:
        raise MailError(f"메일을 찾을 수 없습니다: {folder} / UID {uid}")
    return parse(raw)


def read(uid, folder="INBOX", max_chars=20000):
    msg = _message(uid, folder)
    text, files = body_and_attachments(msg)
    max_chars = max(1, max_chars)
    return {
        "uid": int(uid),
        "folder": folder,
        "date": header(msg, "Date"),
        "from": header(msg, "From"),
        "to": header(msg, "To"),
        "cc": header(msg, "Cc"),
        "subject": header(msg, "Subject"),
        "attachments": [
            {"index": i, "name": name, "size_kb": round(len(_content(part)) / 1024, 1)}
            for i, (name, part) in enumerate(files, 1)
        ],
        "body": text[:max_chars],
        "truncated": len(text) > max_chars,
    }


def save_attachment(uid, index, folder="INBOX"):
    _, files = body_and_attachments(_message(uid, folder))
    if not 1 <= index <= len(files):
        raise MailError(f"첨부파일 번호가 잘못됐습니다. 이 메일의 첨부파일은 {len(files)}개입니다.")
    name, part = files[index - 1]
    data = _content(part)
    path = attachments.save(name, data)
    return {"path": str(path), "size_kb": round(len(data) / 1024, 1)}
