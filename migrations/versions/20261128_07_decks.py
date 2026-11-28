"""Create the decks table."""

import sqlalchemy as sa
from alembic import op

revision = "20261128_07"
down_revision = "20261128_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("visibility", sa.String(10), server_default=sa.text("'private'"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_decks_name_nonempty")),
        sa.CheckConstraint(
            "visibility IN ('private', 'by_link', 'public')", name=op.f("ck_decks_visibility")
        ),
    )
    op.create_index(
        "uq_decks_user_name_lower", "decks", ["user_id", sa.text("lower(name)")], unique=True
    )
    op.execute("""
        CREATE FUNCTION touch_decks_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER touch_decks_updated_at
        BEFORE UPDATE ON decks
        FOR EACH ROW EXECUTE FUNCTION touch_decks_updated_at()
    """)


def downgrade() -> None:
    op.drop_table("decks")
    op.execute("DROP FUNCTION touch_decks_updated_at()")
