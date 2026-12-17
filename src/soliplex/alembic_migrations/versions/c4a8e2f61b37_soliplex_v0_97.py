"""soliplex-v0.97

Authz: add 'SkillAuthor' and 'SkillkitSkill'

Revision ID: c4a8e2f61b37
Revises: 6fc1ea379a76
Create Date: 2026-12-16 16:00:00

"""

import typing

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4a8e2f61b37"
down_revision: str | typing.Sequence[str] | None = "6fc1ea379a76"
branch_labels: str | typing.Sequence[str] | None = None
depends_on: str | typing.Sequence[str] | None = None


def upgrade(engine_name: str) -> None:
    """Upgrade schema."""
    globals()[f"upgrade_{engine_name}"]()


def downgrade(engine_name: str) -> None:
    """Downgrade schema."""
    globals()[f"downgrade_{engine_name}"]()


def upgrade_agui() -> None:
    """Upgrade agui schema."""
    pass


def downgrade_agui() -> None:
    """Downgrade agui schema."""
    pass


def upgrade_authz() -> None:
    """Upgrade authz schema."""
    op.create_table(
        "skill_authors",
        sa.Column("id_", sa.Integer(), nullable=False),
        sa.Column("json_path", sa.String(), nullable=False),
        sa.Column("created", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id_", name=op.f("pk_skill_authors")),
        sa.UniqueConstraint(
            "json_path", name=op.f("uq_skill_authors_json_path")
        ),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "skillkit_skills",
        sa.Column("id_", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("created", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["skill_authors.id_"],
            name=op.f("fk_skillkit_skills_owner_id_skill_authors"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id_", name=op.f("pk_skillkit_skills")),
        sa.UniqueConstraint("name", name=op.f("uq_skillkit_skills_name")),
    )


def downgrade_authz() -> None:
    """Downgrade authz schema."""
    op.drop_table("skillkit_skills")
    op.drop_table("skill_authors")
