"""practice_sessions

Revision ID: f518451e241e
Revises: 20261129_10
Create Date: 2026-12-01 19:12:26.520106

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f518451e241e"
down_revision: str | Sequence[str] | None = "20261129_10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "practice_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("deck_id", sa.Uuid(), nullable=True),
        sa.Column(
            "mode",
            sa.Enum("forward", "reverse", name="mode", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "finish_reason",
            sa.Enum(
                "completed",
                "interrupted",
                "deck_deleted",
                name="finish_reason",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (finish_reason IS NULL)",
            name=op.f("ck_practice_sessions_finish_state"),
        ),
        sa.ForeignKeyConstraint(
            ["deck_id"],
            ["decks.id"],
            name=op.f("fk_practice_sessions_deck_id_decks"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_practice_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_practice_sessions")),
    )
    op.create_index(
        op.f("ix_practice_sessions_deck_id"), "practice_sessions", ["deck_id"], unique=False
    )
    op.create_table(
        "practice_session_cards",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("card_id", sa.Uuid(), nullable=True),
        sa.Column("original_card_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "card_id = original_card_id", name=op.f("ck_practice_session_cards_card_identity")
        ),
        sa.ForeignKeyConstraint(
            ["card_id"],
            ["cards.id"],
            name=op.f("fk_practice_session_cards_card_id_cards"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["practice_sessions.id"],
            name=op.f("fk_practice_session_cards_session_id_practice_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_practice_session_cards")),
        sa.UniqueConstraint("session_id", "original_card_id", name="uq_session_card_original"),
        sa.UniqueConstraint("session_id", "position", name="uq_session_card_position"),
    )
    op.create_index(
        op.f("ix_practice_session_cards_card_id"),
        "practice_session_cards",
        ["card_id"],
        unique=False,
    )
    op.create_table(
        "practice_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("session_card_id", sa.Uuid(), nullable=False),
        sa.Column("grade", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ef", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("interval", sa.Integer(), nullable=False),
        sa.Column("repetitions", sa.Integer(), nullable=False),
        sa.Column("is_new", sa.Boolean(), nullable=False),
        sa.Column("learned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("grade IN (1,2,4,5)", name=op.f("ck_practice_reviews_grade")),
        sa.ForeignKeyConstraint(
            ["session_card_id"],
            ["practice_session_cards.id"],
            name=op.f("fk_practice_reviews_session_card_id_practice_session_cards"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_practice_reviews_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_practice_reviews")),
        sa.UniqueConstraint("session_card_id", name=op.f("uq_practice_reviews_session_card_id")),
        sa.UniqueConstraint("user_id", "event_id", name=op.f("uq_practice_reviews_user_id")),
    )

    op.execute("""
        CREATE FUNCTION close_deleted_deck_sessions() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE practice_sessions
            SET finished_at = clock_timestamp(), finish_reason = 'deck_deleted'
            WHERE deck_id = OLD.id AND finished_at IS NULL;
            RETURN OLD;
        END $$;
    """)
    op.execute("""CREATE TRIGGER close_sessions BEFORE DELETE ON decks FOR EACH ROW
                  EXECUTE FUNCTION close_deleted_deck_sessions()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER close_sessions ON decks")
    op.execute("DROP FUNCTION close_deleted_deck_sessions()")
    op.drop_table("practice_reviews")
    op.drop_index(op.f("ix_practice_session_cards_card_id"), table_name="practice_session_cards")
    op.drop_table("practice_session_cards")
    op.drop_index(op.f("ix_practice_sessions_deck_id"), table_name="practice_sessions")
    op.drop_table("practice_sessions")
