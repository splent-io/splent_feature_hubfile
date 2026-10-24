"""Uploads under way, by upload_id (HF-4)

Revision ID: hubfile0003_upload_sessions
Revises: hubfile0002_storage
Create Date: 2026-10-24 18:30:00.000000

An upload was staged in a folder per account, which the upload page emptied
on every GET, so two tabs emptied each other's, and the dataset took
whatever the folder held. Each upload has an id and a row now
(upload_session), and each file staged in it another (staged_file), which
the dataset takes by the parts its form names. Both go with the account,
and the files with their upload.

The downgrade drops them, with the uploads under way.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "hubfile0003_upload_sessions"
down_revision = "hubfile0002_storage"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "upload_session",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
            name="fk_upload_session_user_id_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_upload_session_user_id"), "upload_session", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_upload_session_expires_at"),
        "upload_session",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "staged_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("upload_id", sa.String(length=32), nullable=False),
        sa.Column("part", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "directory_path", sa.String(length=255), server_default="", nullable=False
        ),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("artifact_type", sa.String(length=32), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["upload_session.id"],
            name="fk_staged_file_upload_id_upload_session",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_staged_file_upload_id"), "staged_file", ["upload_id"], unique=False
    )


def downgrade():
    # Their indexes go with them: MariaDB refuses to drop the one a foreign
    # key stands on first.
    op.drop_table("staged_file")
    op.drop_table("upload_session")
