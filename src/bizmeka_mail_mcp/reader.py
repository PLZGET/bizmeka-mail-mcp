"""IMAP 접근.

메일함은 항상 EXAMINE(읽기 전용)으로 열고 BODY.PEEK 으로만 읽는다.
따라서 읽음 표시가 바뀌지 않으며, 삭제/이동/발송 기능은 없다.
서버에 쓰는 동작은 임시보관함에 새 초안을 더하는 save_draft 하나뿐이다.
"""

import base64
import email
import email.policy
import imaplib
import re
import ssl
from contextlib import contextmanager
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parsedate_to_datetime
from html.parser import HTMLParser

from . import account, attachments
from .errors import LoginRejected, MailError

TIMEOUT = 30
FALLBACK_SCAN = 1000  # 서버가 못 찾을 때 직접 비교할 최근 메일 수
BODY_BYTES = 200 * 1024  # 본문 검색에서 메일마다 받을 앞부분. 큰 첨부는 받지 않는다
BODY_BATCH = 100
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
HEADER_ITEMS = ("(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE "
                "MESSAGE-ID IN-REPLY-TO REFERENCES)])")
_header_cache = {}  # {(서버, 계정, 메일함, UIDVALIDITY): {uid: row}}. 디스크에는 남기지 않는다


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
    acc = account.load()
    conn = login(acc)
    conn.known_headers = {}
    try:
        if folder is not None:
            typ, data = conn.select(quote(encode_utf7(folder)), readonly=True)
            if typ != "OK":
                raise MailError(f"메일함을 열 수 없습니다: {folder} ({data!r})")
            validity = conn.response("UIDVALIDITY")[1][0]
            if validity:
                key = (acc.host, acc.user, canonical(folder), validity)
                conn.known_headers = _header_cache.setdefault(key, {})
        yield conn
    except (imaplib.IMAP4.error, OSError) as e:
        raise MailError(f"메일 서버 오류: {e}") from e
    finally:
        close(conn)


def canonical(folder):
    """INBOX 만은 대소문자를 구분하지 않는다. 비즈메카는 Inbox 로 알려준다."""
    return "INBOX" if folder.upper() == "INBOX" else folder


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

def _list(conn):
    """[(속성, 이름)] 을 돌려준다."""
    typ, data = conn.list()
    if typ != "OK":
        raise MailError("메일함 목록을 가져오지 못했습니다.")
    found = []
    for item in data:
        line = item[0] if isinstance(item, tuple) else item
        m = re.match(rb'\(([^)]*)\) (?:"(?:\\.|[^"])*"|NIL) (.+)$', line or b"")
        if not m:
            continue
        # 이름이 literal 로 오면 tuple 의 두 번째에 들어 있다.
        raw = (item[1] if isinstance(item, tuple) else m[2]).decode("ascii", "replace").strip()
        if raw.startswith('"'):
            raw = re.sub(r"\\(.)", r"\1", raw[1:-1])
        found.append((m[1].decode("ascii", "replace").lower().split(), canonical(decode_utf7(raw))))
    return found


def _special(conn, flag, default):
    """\\Sent, \\Drafts 처럼 용도가 정해진 메일함의 이름."""
    return next((name for flags, name in _list(conn) if flag in flags), default)


def folders():
    rows = []
    with session() as conn:
        for flags, name in _list(conn):
            if "\\noselect" in flags:
                continue
            typ, data = conn.status(quote(encode_utf7(name)), "(MESSAGES UNSEEN)")
            counts = dict(re.findall(rb"(MESSAGES|UNSEEN) (\d+)", data[0] or b"")) if typ == "OK" else {}
            rows.append({
                "name": name,
                "messages": int(counts[b"MESSAGES"]) if b"MESSAGES" in counts else None,
                "unread": int(counts[b"UNSEEN"]) if b"UNSEEN" in counts else None,
            })
    return rows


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


def _fetch(conn, uids, items):
    """(uid, 메타데이터, 내용) 을 하나씩 돌려준다."""
    if not uids:
        return
    typ, data = conn.uid("FETCH", ",".join(map(str, uids)), items)
    if typ != "OK":
        raise MailError("메일을 가져오지 못했습니다.")
    for i, item in enumerate(data):
        if isinstance(item, tuple):
            # UID/FLAGS 는 내용 앞이나 뒤 어느 쪽에든 올 수 있다.
            tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
            meta, content = item[0] + b" " + tail, item[1]
        else:
            meta, content = item or b"", b""
        if uid := re.search(rb"UID (\d+)", meta):
            yield int(uid[1]), meta, content


def _unread(meta):
    flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
    return b"\\Seen" not in (flags[1] if flags else b"")


def _headers(conn, uids):
    """UID 목록의 헤더 요약을 최신순으로 돌려준다. 이미 받은 헤더는 다시 받지 않는다."""
    known = conn.known_headers
    old = [u for u in uids if u in known]
    for uid, meta, raw in _fetch(conn, [u for u in uids if u not in known], HEADER_ITEMS):
        if not raw:
            continue
        size = re.search(rb"RFC822\.SIZE (\d+)", meta)
        msg = parse(raw)
        known[uid] = {
            "uid": uid,
            "date": header(msg, "Date"),
            "from": header(msg, "From"),
            "to": header(msg, "To"),
            "subject": header(msg, "Subject"),
            "unread": _unread(meta),
            "size_kb": round(int(size[1]) / 1024, 1) if size else None,
            "_id": message_ids(msg, "Message-ID"),
            "_refs": message_ids(msg, "In-Reply-To") | message_ids(msg, "References"),
        }
    for uid, meta, _ in _fetch(conn, old, "(UID FLAGS)"):  # 읽음 상태는 바뀔 수 있다
        known[uid]["unread"] = _unread(meta)
    return [known[u] for u in sorted(uids, reverse=True) if u in known]


def message_ids(msg, name):
    return set(re.findall(r"<[^<>\s]+>", header(msg, name)))


def _public(row):
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _search_bodies(conn, uids, needle):
    """본문에 needle 이 있는 {uid: 앞뒤 문장}."""
    found = {}
    for i in range(0, len(uids), BODY_BATCH):
        for uid, _, raw in _fetch(conn, uids[i:i + BODY_BATCH], f"(UID BODY.PEEK[]<0.{BODY_BYTES}>)"):
            text = re.sub(r"\s+", " ", body_and_attachments(parse(raw))[0])
            at = text.casefold().find(needle)
            if at >= 0:
                found[uid] = text[max(0, at - 40):at + len(needle) + 40]
    return found


def find(folder="INBOX", query="", field="subject", since="", before="",
         unread_only=False, limit=20):
    limit = max(1, min(limit, 100))
    keys = {"subject": "SUBJECT", "from": "FROM", "to": "TO", "body": "BODY", "all": "TEXT"}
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
        if query:
            try:
                uids = _uids(conn, criteria + [keys[field]], query.encode())
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error:
                uids = []
        else:
            uids = _uids(conn, criteria or ["ALL"])
        if uids or not query:
            return {"total": len(uids), "messages": [_public(r) for r in _headers(conn, uids[-limit:])]}

        # 비즈메카는 SUBJECT/BODY/TEXT 검색에 항상 0건을 돌려주므로 직접 비교한다.
        recent = _uids(conn, criteria or ["ALL"])[-FALLBACK_SCAN:]
        needle = re.sub(r"\s+", " ", query).strip().casefold()
        cols = {"all": ["subject", "from", "to"], "body": []}.get(field, [field])
        rows = _headers(conn, recent)
        hits = {r["uid"]: _public(r) for r in rows if any(needle in r[c].casefold() for c in cols)}
        if field in ("body", "all"):
            snippets = _search_bodies(conn, [u for u in recent if u not in hits], needle)
            hits |= {r["uid"]: _public(r) | {"snippet": snippets[r["uid"]]}
                     for r in rows if r["uid"] in snippets}
        return {
            "total": len(hits),
            "messages": [hits[u] for u in sorted(hits, reverse=True)[:limit]],
            "note": f"서버 검색 결과가 없어 조건에 맞는 최근 {len(recent)}통을 직접 비교했습니다.",
        }


# --- 대화 -----------------------------------------------------------------

def bare_subject(subject):
    return re.sub(r"^(?:\s*(?:re|fw|fwd|회신|전달)\s*:)+", "", subject, flags=re.I).strip().casefold()


def _when(row):
    try:
        return parsedate_to_datetime(row["date"])
    except (TypeError, ValueError):
        return None


def thread(uid, folder="INBOX", days=30):
    folder = canonical(folder)
    with session(folder) as conn:
        sent = _special(conn, "\\sent", "Sent")
        start = next(iter(_headers(conn, [uid])), None)
    if not start:
        raise MailError(f"메일을 찾을 수 없습니다: {folder} / UID {uid}")
    start = {"folder": folder} | start
    criteria = ["ALL"]
    if when := _when(start):
        first, last = when.date() - timedelta(days), when.date() + timedelta(days + 1)
        criteria = ["SINCE", imap_date(first.isoformat()), "BEFORE", imap_date(last.isoformat())]
    rows = [start]
    for name in dict.fromkeys([folder, "INBOX", sent]):
        with session(name) as conn:
            uids = _uids(conn, criteria)[-FALLBACK_SCAN:]
            rows += [r for r in ({"folder": name} | r for r in _headers(conn, uids))
                     if (r["folder"], r["uid"]) != (folder, uid)]

    ids, members = start["_id"] | start["_refs"], []
    while True:  # 서로 가리키는 메일이 더 나오지 않을 때까지 넓힌다
        more = [r for r in rows if r not in members and (r is start or ids & (r["_id"] | r["_refs"]))]
        if not more:
            break
        members += more
        for r in more:
            ids |= r["_id"] | r["_refs"]
    result = {}
    if len(members) == 1:
        subject = bare_subject(start["subject"])
        same = [r for r in rows if subject and bare_subject(r["subject"]) == subject]
        # 매일 같은 제목으로 오는 알림을 묶지 않도록 답장이나 전달이 있을 때만 쓴다.
        if any(r["subject"].strip().casefold() != subject for r in same):
            members = same
            result["note"] = "답장 연결 정보가 없어 제목이 같은 메일을 묶었습니다. 다른 대화가 섞일 수 있습니다."
    members.sort(key=lambda r: when.timestamp() if (when := _when(r)) else 0)
    return {"total": len(members), "messages": [_public(r) for r in members]} | result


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


# --- 초안 -----------------------------------------------------------------

def save_draft(body, to="", subject="", cc="", reply_to_uid=0, folder="INBOX"):
    """임시보관함에 새 초안을 더한다. 보내지 않으며 기존 메일은 건드리지 않는다."""
    user = account.load().user
    draft = EmailMessage(policy=email.policy.SMTP)
    if reply_to_uid:
        original = _message(reply_to_uid, folder)
        to = to or header(original, "Reply-To") or header(original, "From")
        old_subject = header(original, "Subject")
        subject = subject or (old_subject if re.match(r"\s*re\s*:", old_subject, re.I) else f"RE: {old_subject}")
        if message_id := header(original, "Message-ID"):
            draft["In-Reply-To"] = message_id
            draft["References"] = f"{header(original, 'References')} {message_id}".strip()
        body += (
            "\n\n-----Original Message-----\n"
            f"From: {header(original, 'From')}\nSent: {header(original, 'Date')}\n"
            f"To: {header(original, 'To')}\nSubject: {old_subject}\n\n"
            f"{body_and_attachments(original)[0]}")
    try:
        draft["From"] = user
        if to:
            draft["To"] = to
        if cc:
            draft["Cc"] = cc
        draft["Subject"] = subject
    except (ValueError, IndexError) as e:
        raise MailError(f"받는사람이나 제목 형식이 잘못됐습니다: {e}") from None
    draft["Date"] = formatdate(localtime=True)
    draft["Message-ID"] = make_msgid(domain=user.rpartition("@")[2])  # 기본값은 PC 이름을 넣는다
    draft.set_content(body)
    with session() as conn:
        drafts = _special(conn, "\\drafts", "Drafts")
        typ, data = conn.append(quote(encode_utf7(drafts)), "(\\Draft \\Seen)", None, draft.as_bytes())
        if typ != "OK":
            raise MailError(f"초안을 저장하지 못했습니다: {data!r}")
    return {"folder": drafts, "to": to, "cc": cc, "subject": subject,
            "note": "보내지 않았습니다. 웹메일의 임시보관함에서 확인하고 직접 보내야 합니다."}
