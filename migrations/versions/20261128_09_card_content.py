"""Add card content and SM-2 fields while preserving BE-18 rows."""

import sqlalchemy as sa
from alembic import op

revision = "20261128_09"
down_revision = "20261128_08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cards", sa.Column("note", sa.Text()))
    op.add_column("cards", sa.Column("ef", sa.Numeric(), server_default="2.5", nullable=False))
    op.add_column("cards", sa.Column("interval", sa.Integer(), server_default="0", nullable=False))
    op.add_column(
        "cards", sa.Column("repetitions", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("cards", sa.Column("learned_at", sa.DateTime(timezone=True)))
    op.add_column(
        "cards",
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_cards_deck_created_id", "cards", ["deck_id", "created_at", "id"])
    op.create_table(
        "card_meanings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "card_id", sa.Uuid(), sa.ForeignKey("cards.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("dictionary_name", sa.Text()),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "btrim(definition) <> ''", name=op.f("ck_card_meanings_definition_nonempty")
        ),
        sa.UniqueConstraint("card_id", "position"),
    )
    op.create_table(
        "meaning_examples",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "meaning_id",
            sa.Uuid(),
            sa.ForeignKey("card_meanings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint("btrim(text) <> ''", name=op.f("ck_meaning_examples_text_nonempty")),
        sa.UniqueConstraint("meaning_id", "position"),
    )


def downgrade() -> None:
    op.drop_table("meaning_examples")
    op.drop_table("card_meanings")
    op.drop_index("ix_cards_deck_created_id", table_name="cards")
    for name in ("created_at", "learned_at", "repetitions", "interval", "ef", "note"):
        op.drop_column("cards", name)
