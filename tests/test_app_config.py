import pytest
from pydantic import ValidationError

from src.core.config import AppConfig, Environment


def test_default_environment() -> None:
    assert AppConfig().env is Environment.DEVELOPMENT


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("development", Environment.DEVELOPMENT),
        ("sandbox", Environment.SANDBOX),
        ("production", Environment.PRODUCTION),
    ],
)
def test_environment(value: str, expected: Environment) -> None:
    config = AppConfig.model_validate({"env": value})
    assert config.env is expected
    assert config.model_dump(mode="json")["env"] == value


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"env": "prodution"})
