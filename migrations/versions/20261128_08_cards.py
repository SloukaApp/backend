"""Create the card table and index decks by owner."""

import sqlalchemy as sa
from alembic import op

revision = "20261128_08"
down_revision = "20261128_07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_decks_user_id", "decks", ["user_id"])
    op.create_table(
        "cards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "deck_id", sa.Uuid(), sa.ForeignKey("decks.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("word", sa.Text(), nullable=False),
        sa.Column("is_new", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("btrim(word) <> ''", name=op.f("ck_cards_word_nonempty")),
        sa.CheckConstraint("is_new = (next_review_at IS NULL)", name=op.f("ck_cards_review_state")),
    )
    op.create_index(
        "uq_cards_deck_word_lower", "cards", ["deck_id", sa.text("lower(word)")], unique=True
    )


def downgrade() -> None:
    op.drop_table("cards")
    op.drop_index("ix_decks_user_id", table_name="decks")
