"""create unified word releases

Revision ID: 20261230_02
Revises: 20261213_01
Create Date: 2026-12-30 20:34:16.263298

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261230_02"
down_revision: str | Sequence[str] | None = "20261213_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "dictionary_releases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("compiler_version", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False),
        sa.Column("form_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "state IN ('building','ready','failed')",
            name=op.f("ck_dictionary_releases_release_state"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dictionary_releases")),
    )
    op.create_index(
        "uq_dictionary_ready",
        "dictionary_releases",
        ["fingerprint"],
        unique=True,
        postgresql_where="state = 'ready'",
    )
    op.create_table(
        "words",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_words")),
        sa.UniqueConstraint("identity", name=op.f("uq_words_identity")),
    )
    op.create_table(
        "active_dictionary_release",
        sa.Column("singleton", sa.Boolean(), nullable=False),
        sa.Column("release_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("singleton", name=op.f("ck_active_dictionary_release_singleton")),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["dictionary_releases.id"],
            name=op.f("fk_active_dictionary_release_release_id_dictionary_releases"),
        ),
        sa.PrimaryKeyConstraint("singleton", name=op.f("pk_active_dictionary_release")),
    )
    op.create_table(
        "dictionary_release_sources",
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("checksum", sa.String(), nullable=False),
        sa.Column("attribution", sa.String(), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["dictionary_releases.id"],
            name=op.f("fk_dictionary_release_sources_release_id_dictionary_releases"),
        ),
        sa.PrimaryKeyConstraint("release_id", "code", name=op.f("pk_dictionary_release_sources")),
    )
    op.create_table(
        "word_versions",
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("lemma", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("part_of_speech", sa.String(), nullable=True),
        sa.Column("homonym", sa.String(), nullable=True),
        sa.Column("preview", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["dictionary_releases.id"],
            name=op.f("fk_word_versions_release_id_dictionary_releases"),
        ),
        sa.ForeignKeyConstraint(
            ["word_id"], ["words.id"], name=op.f("fk_word_versions_word_id_words")
        ),
        sa.PrimaryKeyConstraint("release_id", "word_id", name=op.f("pk_word_versions")),
    )
    op.create_index(
        "ix_word_lookup",
        "word_versions",
        ["release_id", "key"],
        unique=False,
        postgresql_ops={"key": "varchar_pattern_ops"},
    )
    op.create_table(
        "dictionary_source_records",
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("locator", sa.String(), nullable=False),
        sa.Column("lemma", sa.String(), nullable=False),
        sa.Column("tag", sa.String(), nullable=True),
        sa.Column("grammar", sa.String(), nullable=True),
        sa.Column("homonym", sa.String(), nullable=True),
        sa.Column("part_of_speech", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["release_id", "source"],
            ["dictionary_release_sources.release_id", "dictionary_release_sources.code"],
            name=op.f("fk_dictionary_source_records_release_id_dictionary_release_sources"),
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id"],
            ["word_versions.release_id", "word_versions.word_id"],
            name=op.f("fk_dictionary_source_records_release_id_word_versions"),
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "word_id", "record_no", name=op.f("pk_dictionary_source_records")
        ),
        sa.UniqueConstraint("release_id", "source", "locator", "word_id", name="uq_record_word"),
    )
    op.create_index(
        "uq_article_locator",
        "dictionary_source_records",
        ["release_id", "source", "locator"],
        unique=True,
        postgresql_where="source <> 'grammardb'",
    )
    op.create_table(
        "word_senses",
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("sense_no", sa.Integer(), nullable=False),
        sa.CheckConstraint("sense_no > 0", name=op.f("ck_word_senses_sense_number")),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id"],
            ["word_versions.release_id", "word_versions.word_id"],
            name=op.f("fk_word_senses_release_id_word_versions"),
        ),
        sa.PrimaryKeyConstraint("release_id", "word_id", "sense_no", name=op.f("pk_word_senses")),
    )
    op.create_table(
        "dictionary_article_parts",
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('label','phrase','related')",
            name=op.f("ck_dictionary_article_parts_article_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no"],
            [
                "dictionary_source_records.release_id",
                "dictionary_source_records.word_id",
                "dictionary_source_records.record_no",
            ],
            name=op.f("fk_dictionary_article_parts_release_id_dictionary_source_records"),
        ),
        sa.PrimaryKeyConstraint(
            "release_id",
            "word_id",
            "record_no",
            "position",
            name=op.f("pk_dictionary_article_parts"),
        ),
    )
    op.create_table(
        "synonym_members",
        sa.Column("group_no", sa.Integer(), nullable=False),
        sa.Column("spelling", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=True),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no"],
            [
                "dictionary_source_records.release_id",
                "dictionary_source_records.word_id",
                "dictionary_source_records.record_no",
            ],
            name=op.f("fk_synonym_members_release_id_dictionary_source_records"),
        ),
        sa.PrimaryKeyConstraint(
            "group_no",
            "release_id",
            "word_id",
            "record_no",
            "position",
            name=op.f("pk_synonym_members"),
        ),
    )
    op.create_index("ix_synonym_reverse", "synonym_members", ["release_id", "key"], unique=False)
    op.create_table(
        "word_definitions",
        sa.Column("sense_no", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("number", sa.String(), nullable=True),
        sa.Column("reference", sa.String(), nullable=True),
        sa.Column("reference_number", sa.String(), nullable=True),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no"],
            [
                "dictionary_source_records.release_id",
                "dictionary_source_records.word_id",
                "dictionary_source_records.record_no",
            ],
            name=op.f("fk_word_definitions_release_id_dictionary_source_records"),
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "sense_no"],
            ["word_senses.release_id", "word_senses.word_id", "word_senses.sense_no"],
            name="fk_definition_sense",
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "word_id", "record_no", "position", name=op.f("pk_word_definitions")
        ),
    )
    op.create_table(
        "word_forms",
        sa.Column("spelling", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("tag", sa.String(), nullable=False),
        sa.Column("variant", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=True),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no"],
            [
                "dictionary_source_records.release_id",
                "dictionary_source_records.word_id",
                "dictionary_source_records.record_no",
            ],
            name=op.f("fk_word_forms_release_id_dictionary_source_records"),
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "word_id", "record_no", "position", name=op.f("pk_word_forms")
        ),
    )
    op.create_index("ix_form_lookup", "word_forms", ["release_id", "key"], unique=False)
    op.create_table(
        "word_spellings",
        sa.Column("spelling", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no"],
            [
                "dictionary_source_records.release_id",
                "dictionary_source_records.word_id",
                "dictionary_source_records.record_no",
            ],
            name=op.f("fk_word_spellings_release_id_dictionary_source_records"),
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "word_id", "record_no", "position", name=op.f("pk_word_spellings")
        ),
    )
    op.create_index(
        "ix_spelling_lookup",
        "word_spellings",
        ["release_id", "key"],
        unique=False,
        postgresql_ops={"key": "varchar_pattern_ops"},
    )
    op.create_table(
        "dictionary_definition_parts",
        sa.Column("part_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("citation", sa.String(), nullable=True),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("word_id", sa.Uuid(), nullable=False),
        sa.Column("record_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('example','label','note')",
            name=op.f("ck_dictionary_definition_parts_definition_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "word_id", "record_no", "position"],
            [
                "word_definitions.release_id",
                "word_definitions.word_id",
                "word_definitions.record_no",
                "word_definitions.position",
            ],
            name=op.f("fk_dictionary_definition_parts_release_id_word_definitions"),
        ),
        sa.PrimaryKeyConstraint(
            "part_no",
            "release_id",
            "word_id",
            "record_no",
            "position",
            name=op.f("pk_dictionary_definition_parts"),
        ),
    )

    op.execute("INSERT INTO active_dictionary_release (singleton) VALUES (true)")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("dictionary_definition_parts")
    op.drop_index(
        "ix_spelling_lookup",
        table_name="word_spellings",
        postgresql_ops={"key": "varchar_pattern_ops"},
    )
    op.drop_table("word_spellings")
    op.drop_index("ix_form_lookup", table_name="word_forms")
    op.drop_table("word_forms")
    op.drop_table("word_definitions")
    op.drop_index("ix_synonym_reverse", table_name="synonym_members")
    op.drop_table("synonym_members")
    op.drop_table("dictionary_article_parts")
    op.drop_table("word_senses")
    op.drop_table("dictionary_source_records")
    op.drop_index(
        "ix_word_lookup", table_name="word_versions", postgresql_ops={"key": "varchar_pattern_ops"}
    )
    op.drop_table("word_versions")
    op.drop_table("dictionary_release_sources")
    op.drop_table("active_dictionary_release")
    op.drop_table("words")
    op.drop_index(
        "uq_dictionary_ready", table_name="dictionary_releases", postgresql_where="state = 'ready'"
    )
    op.drop_table("dictionary_releases")
