"""메일 계정 정보를 Windows 자격 증명 관리자에 보관한다."""

import json
from dataclasses import dataclass, field

import pywintypes
import win32cred

from .errors import MailError

TARGET = "bizmeka-mail-mcp:account"
ERROR_NOT_FOUND = 1168


@dataclass
class Account:
    host: str
    port: int
    user: str
    password: str = field(repr=False)


def save(account):
    blob = json.dumps(
        {"host": account.host, "port": account.port, "password": account.password})
    win32cred.CredWrite({
        "Type": win32cred.CRED_TYPE_GENERIC,
        "TargetName": TARGET,
        "UserName": account.user,
        "CredentialBlob": blob,
        "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
    }, 0)


def load():
    try:
        cred = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as e:
        if e.winerror != ERROR_NOT_FOUND:
            raise MailError(f"자격 증명 관리자를 읽지 못했습니다: {e.strerror}") from None
        raise MailError(
            "저장된 메일 계정이 없습니다. 사용자가 터미널에서 "
            "'bizmeka-mail-mcp setup' 을 직접 실행해야 합니다. "
            "채팅으로 비밀번호를 받지 마세요."
        ) from None
    data = json.loads(cred["CredentialBlob"].decode("utf-16-le"))
    return Account(data["host"], data["port"], cred["UserName"], data["password"])


def delete():
    """저장된 계정을 지운다. 지울 것이 없었으면 False."""
    try:
        win32cred.CredDelete(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as e:
        if e.winerror == ERROR_NOT_FOUND:
            return False
        raise
    return True
