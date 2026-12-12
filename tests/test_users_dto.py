from secrets import token_urlsafe

from src.modules.users.dto import CreateUserInput


def test_registration_password_is_excluded_from_dto_repr() -> None:
    password = token_urlsafe(24)
    data = CreateUserInput(
        email="test@example.org", password=password, consent=True, consent_version="test"
    )
    assert password not in repr(data)
    assert password not in str(data)
