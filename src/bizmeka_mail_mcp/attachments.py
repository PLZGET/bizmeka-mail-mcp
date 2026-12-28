"""첨부파일을 PC 에 저장한다. 외부에서 온 파일이므로 이름과 형식을 믿지 않는다."""

import re
from pathlib import Path

from .errors import MailError

SAVE_DIR = Path.home() / "Downloads" / "bizmeka-mail"
BLOCKED = set(
    ".exe .msi .msix .appx .com .scr .pif .cpl .bat .cmd .ps1 .psm1 .vbs .vbe .js .jse "
    ".wsf .wsh .hta .lnk .url .reg .jar .iso .img .vhd .vhdx".split())
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "attachment"
    if RESERVED.match(name):
        name = "_" + name
    path = Path(name)
    return path.stem[:120] + path.suffix[:20]


def save(name, data):
    """겹치지 않는 이름으로 저장하고 경로를 돌려준다."""
    name = safe_name(name)
    stem, suffix = Path(name).stem, Path(name).suffix
    if suffix.lower() in BLOCKED:
        raise MailError(f"실행될 수 있는 파일은 저장하지 않습니다: {name}")
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = SAVE_DIR / (name if n == 1 else f"{stem} ({n}){suffix}")
        try:
            with open(path, "xb") as f:
                f.write(data)
            break
        except FileExistsError:
            n += 1
    try:  # 인터넷에서 받은 파일로 표시해 Office 가 제한된 보기로 열게 한다
        with open(f"{path}:Zone.Identifier", "w", encoding="ascii") as f:
            f.write("[ZoneTransfer]\nZoneId=3\n")
    except OSError:
        pass  # NTFS 가 아닌 드라이브
    return path
