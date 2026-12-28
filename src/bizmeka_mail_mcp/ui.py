"""setup 화면. MCP 서버 실행 중에는 stdout 을 쓰면 안 되므로 불러오지 않는다."""

import msvcrt
import sys

import pywintypes
import win32clipboard
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel

ENTER, BACKSPACE, CTRL_C, CTRL_V = "\r\n", "\b", "\x03", "\x16"


def make_console():
    # 출력을 파일로 돌리면 cp949 라서 이모지를 쓸 수 없다. 멈추지 말고 ? 로 바꾼다.
    sys.stdout.reconfigure(errors="replace")
    return Console(highlight=False)


def clipboard_text():
    try:
        win32clipboard.OpenClipboard()
    except pywintypes.error:
        return ""
    try:
        return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT).strip()
    except (pywintypes.error, TypeError):  # 텍스트가 아닌 것이 복사된 경우
        return ""
    finally:
        win32clipboard.CloseClipboard()


def read_password(console):
    """입력한 글자를 • 로 보여주며 비밀번호를 받는다. Ctrl+V 도 처리한다."""
    chars = []
    while True:
        ch = msvcrt.getwch()
        if ch in ENTER:
            console.print()
            return "".join(chars)
        if ch == CTRL_C:
            raise KeyboardInterrupt
        if ch in "\x00\xe0":  # 방향키 등은 두 번에 나뉘어 들어온다
            msvcrt.getwch()
        elif ch == BACKSPACE:
            if chars:
                chars.pop()
                console.file.write("\b \b")
        else:
            new = clipboard_text() if ch == CTRL_V else ch
            new = "".join(c for c in new if c.isprintable())
            chars += new
            console.file.write("•" * len(new))
        console.file.flush()


def header(console, host, port, bizmeka):
    name = "비즈메카 메일" if bizmeka else "메일"
    console.print()
    console.print(Panel(
        f"📬 [bold]{name} 연결[/]\n[dim]조회와 초안 저장 · {escape(host)}:{port}[/]",
        border_style="cyan", padding=(0, 2), expand=False, width=56))
    if bizmeka:
        console.print(
            "\n  🔑 웹메일 로그인 비밀번호가 아니라 [bold yellow]POP3/IMAP 비밀번호[/]가 필요합니다."
            "\n     [dim]참고: 웹메일 › 환경설정 › 부가기능 설정 › POP3/IMAP 비밀번호 변경[/]")
    console.print()


def ask(console, label):
    console.print(f"  [cyan]›[/] [bold]{label}[/]  ", end="")


def success(console, user):
    console.print(f"  ✅ [bold green]연결됐습니다[/]  [dim]{escape(user)}[/]")
    console.print("     [dim]비밀번호는 Windows 자격 증명 관리자에 저장했습니다.[/]\n")
    console.print("  [bold]다음 단계[/]")
    console.print("  1. Claude Code에 등록합니다. [dim](이미 했다면 생략)[/]")
    console.print("     [cyan]claude mcp add --scope user bizmeka-mail -- bizmeka-mail-mcp[/]", soft_wrap=True)
    console.print('  2. Claude Code를 다시 켜고 이렇게 말해 보세요.')
    console.print('     [cyan]"비즈메카 메일에서 최근 메일 5개 보여줘"[/]\n')


def failure(console, message, *hints):
    console.print(f"  ❌ [bold red]{escape(message)}[/]")
    for hint in hints:
        console.print(f"     [dim]• {escape(hint)}[/]")
    console.print("     [dim]저장한 것은 없습니다.[/]\n")
