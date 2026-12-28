class MailError(Exception):
    """사용자에게 그대로 보여줄 수 있는 오류."""


class LoginRejected(MailError):
    """서버에는 연결됐지만 주소나 비밀번호가 거부됨."""
