"""index dictionary detail by word

Revision ID: 20261230_03
Revises: 20261230_02
Create Date: 2026-12-30 20:53:54.663643

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261230_03"
down_revision: str | Sequence[str] | None = "20261230_02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        "ix_definition_parts_owner",
        "dictionary_definition_parts",
        ["release_id", "word_id", "record_no", "position"],
        unique=False,
    )
    op.create_index("ix_synonym_owner", "synonym_members", ["release_id", "word_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_synonym_owner", table_name="synonym_members")
    op.drop_index("ix_definition_parts_owner", table_name="dictionary_definition_parts")
