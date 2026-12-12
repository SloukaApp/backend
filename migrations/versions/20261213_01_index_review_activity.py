"""Index practice reviews by owner and acceptance time."""

from alembic import op

revision: str = "20261213_01"
down_revision: str = "f518451e241e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_practice_reviews_user_id_accepted_at", "practice_reviews", ["user_id", "accepted_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_practice_reviews_user_id_accepted_at", table_name="practice_reviews")
