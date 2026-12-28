"""명령줄 진입점.

bizmeka-mail-mcp          MCP 서버 실행 (Claude Code 가 호출)
bizmeka-mail-mcp setup    메일 계정 확인 후 저장
bizmeka-mail-mcp logout   저장된 계정 삭제
"""

import argparse
import sys

from . import account, reader
from .errors import LoginRejected, MailError

DEFAULT_HOST = "ezmail.bizmeka.com"
DEFAULT_PORT = 993


def setup(host, port):
    from . import ui

    console = ui.make_console()
    ui.header(console, host, port, bizmeka=host == DEFAULT_HOST)
    try:
        ui.ask(console, "메일 주소:")
        user = input().strip()
        ui.ask(console, "비밀번호: ")
        password = ui.read_password(console)
        console.print()
        if "@" not in user or not password:
            ui.failure(console, "메일 주소 전체와 비밀번호를 모두 입력해 주세요.",
                       "주소는 name@company.co.kr 처럼 @ 뒤까지 입력합니다.")
            return 1
        acc = account.Account(host, port, user, password)
        with console.status(f"로그인 확인 중 [dim]({len(password)}자 입력됨)[/]"):
            reader.close(reader.login(acc))
    except KeyboardInterrupt:
        console.print("\n\n  취소했습니다. 저장한 것은 없습니다.\n")
        return 1
    except LoginRejected as e:
        ui.failure(console, str(e),
                   f"입력한 비밀번호는 {len(password)}자입니다. 실제 글자 수와 같은지 보세요.",
                   "웹메일 로그인 비밀번호와 다를 수 있습니다.",
                   "여러 번 틀리면 계정이 잠길 수 있습니다.")
        return 1
    except MailError as e:
        ui.failure(console, str(e), f"회사 네트워크가 {port} 포트를 막는지 확인하세요.")
        return 1
    account.save(acc)
    ui.success(console, user)
    return 0


def logout():
    print("저장된 계정을 지웠습니다." if account.delete() else "저장된 계정이 없습니다.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="bizmeka-mail-mcp", description="비즈메카 메일 읽기 전용 MCP 서버 (비공식)")
    sub = parser.add_subparsers(dest="command")
    p = sub.add_parser("setup", help="메일 계정을 확인하고 저장")
    p.add_argument("--host", default=DEFAULT_HOST, help=f"IMAP 서버 (기본: {DEFAULT_HOST})")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="IMAP SSL 포트 (기본: 993)")
    sub.add_parser("logout", help="저장된 계정 삭제")
    args = parser.parse_args(argv)

    if args.command == "setup":
        return setup(args.host, args.port)
    if args.command == "logout":
        return logout()
    from .server import mcp
    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
