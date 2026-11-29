"""Store card ease factors with two decimal places."""

import sqlalchemy as sa
from alembic import op

revision = "20261129_10"
down_revision = "20261128_09"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("LOCK TABLE cards IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM cards
                WHERE ef <> round(ef, 2) OR abs(ef) >= 1000000
            ) THEN
                RAISE EXCEPTION 'Some card ease factors cannot fit Numeric(8, 2) exactly';
            END IF;
        END
        $$;
        """
    )
    op.alter_column("cards", "ef", existing_type=sa.Numeric(), type_=sa.Numeric(8, 2))


def downgrade() -> None:
    op.alter_column("cards", "ef", existing_type=sa.Numeric(8, 2), type_=sa.Numeric())
