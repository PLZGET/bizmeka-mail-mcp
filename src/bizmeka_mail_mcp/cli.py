"""명령줄 진입점.

bizmeka-mail-mcp          MCP 서버 실행 (Claude Code 가 호출)
bizmeka-mail-mcp setup    메일 계정 확인 후 저장
bizmeka-mail-mcp logout   저장된 계정 삭제
"""

import argparse
import getpass
import sys

from . import account, reader
from .errors import MailError

DEFAULT_HOST = "ezmail.bizmeka.com"
DEFAULT_PORT = 993


def setup(host, port):
    print(f"메일 연결 설정 ({host}:{port})")
    if host == DEFAULT_HOST:
        print("웹메일 로그인 비밀번호가 아니라 'POP3/IMAP 비밀번호'를 입력하세요.")
        print("웹메일 > 환경설정 > 부가기능 설정 > POP3/IMAP 비밀번호 변경\n")
    user = input("메일 주소 전체: ").strip()
    password = getpass.getpass("비밀번호 (화면에 표시되지 않음): ")
    if not user or not password:
        print("\n입력이 비어 있어 중단했습니다. 저장된 것은 없습니다.")
        return 1
    if not password.isprintable():
        # Windows 의 getpass 는 Ctrl+V 를 붙여넣기가 아닌 제어 문자로 받는다.
        print("\n붙여넣기가 제대로 되지 않았습니다. 비밀번호를 키보드로 직접 입력해 주세요.")
        print("서버에는 접속하지 않았고 저장된 것도 없습니다.")
        return 1
    print(f"입력된 글자 수: {len(password)}\n\n확인 중...")
    acc = account.Account(host, port, user, password)
    try:
        reader.close(reader.login(acc))
    except MailError as e:
        print(f"\n실패: {e}\n저장하지 않았습니다. 여러 번 틀리면 계정이 잠길 수 있습니다.")
        return 1
    account.save(acc)
    print("\n성공: 로그인을 확인하고 Windows 자격 증명 관리자에 저장했습니다.")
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
