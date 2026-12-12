import pytest
from alembic import command
from alembic.config import Config


def test_alembic_preserves_percent_encoded_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = "postgresql+asyncpg://example:a%40b%25c%2Fd@localhost/test"
    monkeypatch.setenv("DB__DSN", dsn)
    config = Config()
    config.set_main_option("script_location", "migrations")

    command.upgrade(config, "base", sql=True)

    assert config.get_main_option("sqlalchemy.url") == dsn
