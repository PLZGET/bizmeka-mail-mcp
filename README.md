# bizmeka-mail-mcp

Claude Code에서 **비즈메카 메일을 읽고, 검색하고, 답장 초안까지 쓰게** 해 주는 MCP 서버입니다. Windows용이며, 내 PC에서만 실행됩니다.

```
비즈메카 메일에서 최근 메일 5개 보여줘
이번 주에 온 공지 메일 요약해줘
25일에 온 메일 요약해줘
이 메일에 첨부된 PDF 저장하고 요약해줘
이 건으로 주고받은 메일 정리하고, 답장 초안 써서 임시보관함에 넣어줘
```

![Claude Code에서 최근 메일 4개를 표로 보고 공지 메일 하나를 요약하는 예시](docs/demo.png)

<sub>이해를 돕기 위해 만든 예시이며, 메일 내용은 모두 가상입니다.</sub>

- **보내거나 지우지 않음:** 발송, 삭제, 이동 기능이 없고, 읽어도 읽음 표시가 바뀌지 않습니다. 메일함에 쓰는 것은 임시보관함에 새 초안을 넣는 것뿐이며, 보내기는 웹메일에서 직접 합니다.
- **SMS 인증 불필요:** 비즈메카가 제공하는 IMAP과 전용 비밀번호를 씁니다.
- **비밀번호 보호:** Windows 자격 증명 관리자에 저장하며, 채팅이나 설정 파일에 적지 않습니다.

## 작동 방식

![Claude Code가 내 PC의 bizmeka-mail-mcp를 통해 비즈메카 메일 서버에서 메일을 읽고, 조회한 내용이 Claude 서버로 전송되는 구조](docs/how-it-works.png)

## 설치

[Claude Code](https://claude.com/claude-code)가 필요합니다. PowerShell에서 차례로 실행하세요.

**1. uv 설치** (이미 있으면 생략)

```powershell
winget install astral-sh.uv
```

설치한 뒤 PowerShell을 새로 여세요.

**2. 프로그램 설치**

```powershell
uv tool install https://github.com/PLZGET/bizmeka-mail-mcp/archive/refs/heads/main.zip
```

`PATH` 경고가 나오면 `uv tool update-shell`을 실행하고 PowerShell을 새로 여세요.

**3. 메일 계정 연결**

```powershell
bizmeka-mail-mcp setup
```

웹메일 로그인 비밀번호가 아니라 **POP3/IMAP 비밀번호**를 입력합니다. 모르면 웹메일의 `환경설정 > 부가기능 설정 > POP3/IMAP 비밀번호 변경`에서 새로 만드세요. 새로 만들면 Outlook이나 휴대폰 메일 앱에 저장된 비밀번호도 바꿔야 합니다.

![setup을 실행해 메일 주소와 비밀번호를 입력하고 연결에 성공한 화면 예시](docs/setup.png)

**4. Claude Code에 등록**

```powershell
claude mcp add --scope user bizmeka-mail -- bizmeka-mail-mcp
```

Claude Code를 다시 켜고 "비즈메카 메일에서 최근 메일 5개 보여줘"라고 해 보세요.

## 다른 AI 프로그램에서 쓰기

내 PC에서 실행되고 MCP를 지원하는 프로그램이면 연결할 수 있습니다. 위의 1~3번은 똑같이 하고, 4번만 아래처럼 바꾸세요.

**Codex**

```powershell
codex mcp add bizmeka-mail -- bizmeka-mail-mcp
```

**Claude 데스크톱 앱, Cursor 등** 설정 파일에 MCP 서버를 적는 프로그램에는 이렇게 추가합니다.

```json
{
  "mcpServers": {
    "bizmeka-mail": { "command": "bizmeka-mail-mcp" }
  }
}
```

- Claude Code와 Codex에서 동작을 확인했습니다.
- 웹에서 쓰는 AI나 서버에서 돌아가는 자동화 도구에서는 내 PC의 프로그램을 실행할 수 없어 쓸 수 없습니다.

## 사용 전에 알아두세요

- 조회한 메일 내용은 답변을 만들기 위해 **Claude로 전송됩니다.** 다른 AI 프로그램에 연결하면 그 회사로 전송됩니다. 회사 메일이라면 외부 AI 사용 정책을 먼저 확인하세요.
- 메일 본문에는 AI를 속이려는 문구가 들어 있을 수 있습니다. 메일 내용을 근거로 다른 작업을 시킬 때는 결과를 확인하세요.
- 확인한 비즈메카 계정에서는 메일함의 **최근 1,000통까지만** 조회됐습니다. 더 오래된 메일은 웹메일에서 찾으세요.
- 비즈메카 서버가 제목과 본문 검색을 지원하지 않아 **프로그램이 메일을 받아 직접 찾습니다.** 처음에는 제목 검색이 10초, 본문 검색이 20초쯤 걸릴 수 있습니다. "12월 메일 중에 계약 얘기 있는지 찾아줘"처럼 기간을 함께 말하면 빨라집니다.
- 본문 검색은 메일마다 앞부분 200KB까지만 봅니다.
- 주고받은 메일을 묶을 때는 기준 메일의 앞뒤 30일을 찾습니다. 더 오래 이어진 대화면 "60일까지 넓혀서 찾아줘"처럼 말하세요.
- 초안은 보내기 전에 **받는 사람과 내용을 꼭 확인하세요.**
- 첨부파일은 `다운로드\bizmeka-mail` 폴더에 저장됩니다. 기존 파일은 덮어쓰지 않고, `.exe`처럼 실행될 수 있는 형식은 저장하지 않습니다. 모르는 사람이 보낸 파일은 열기 전에 확인하세요.

## 제공하는 도구

| 도구 | 하는 일 |
|---|---|
| `list_folders` | 메일함 목록과 전체·안 읽은 메일 수 |
| `find_messages` | 최근 메일 목록, 제목·보낸사람·받는사람·본문 검색, 기간과 안 읽음 조건 |
| `read_message` | 메일 한 통의 본문과 첨부파일 목록 |
| `get_thread` | 답장으로 이어진 메일을 받은메일함과 보낸메일함에서 찾아 묶기 |
| `save_draft` | 새 메일이나 답장 초안을 임시보관함에 저장 (보내지 않음) |
| `save_attachment` | 첨부파일 하나를 내 PC에 저장 |

## 다른 메일 서비스

SSL IMAP과 비밀번호 로그인을 지원하는 서비스라면 서버 주소를 바꿔 쓸 수 있습니다. 실제로 확인한 서비스는 비즈메카뿐입니다.

```powershell
bizmeka-mail-mcp setup --host imap.example.com --port 993
```

계정은 한 번에 하나만 저장됩니다.

## 문제 해결

| 증상 | 확인할 것 |
|---|---|
| 로그인을 거부했습니다 | POP3/IMAP 비밀번호인지, 화면에 나온 글자 수가 맞는지 확인하세요. 여러 번 틀리면 계정이 잠길 수 있습니다. |
| 서버에 연결하지 못했습니다 | 회사 네트워크가 993 포트를 막는지 확인하세요. |
| 해외에서 안 됩니다 | 웹메일의 `환경설정 > 접속 허용국가 설정`을 확인하세요. |

해결되지 않으면 [Issues](https://github.com/PLZGET/bizmeka-mail-mcp/issues)에 오류 문구를 남겨 주세요. 누구나 볼 수 있으니 비밀번호와 메일 내용은 적지 마세요.

## 업데이트

```powershell
uv tool install --reinstall https://github.com/PLZGET/bizmeka-mail-mcp/archive/refs/heads/main.zip
```

저장한 계정은 그대로 유지됩니다. 업데이트한 뒤 Claude Code를 다시 켜세요.

## 삭제

```powershell
claude mcp remove --scope user bizmeka-mail
bizmeka-mail-mcp logout
uv tool uninstall bizmeka-mail-mcp
```

## 개발

```powershell
uv run python -m unittest discover -s tests
```

시험은 가짜 IMAP 서버로 실행되며 실제 계정이 필요 없습니다.

## 라이선스

MIT
