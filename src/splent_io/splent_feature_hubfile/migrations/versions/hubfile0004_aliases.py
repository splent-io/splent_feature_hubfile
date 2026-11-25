"""The paths a file was served under before it was renamed (DM-10)

Revision ID: hubfile0004_aliases
Revises: hubfile0003_upload_sessions
Create Date: 2026-10-25 12:00:00.000000

A file that is renamed leaves its old addresses behind:
/hubfiles/raw/<id>/<old name> answered 400 ("Filename mismatch"), and the
old path under the dataset's DOI a 404. hubfile_alias keeps the folder and
the name a file had, compared byte for byte (utf8mb4_bin), so those
addresses answer with a 308 to the current one; an alias goes with its
file. The migration from version 2.12 fills it for the files it renames
(DM-10: a second file on one path gets ~<id>); nothing else did rename a
file before, so there is nothing to carry over.

The downgrade drops it: the old addresses answer 400 and 404 again.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision = "hubfile0004_aliases"
down_revision = "hubfile0003_upload_sessions"
branch_labels = None
depends_on = None

TABLE = "hubfile_alias"


def _exact(length):
    return sa.String(length).with_variant(
        mysql.VARCHAR(length, charset="utf8mb4", collation="utf8mb4_bin"),
        "mysql",
        "mariadb",
    )


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("hubfile_id", sa.Integer(), nullable=False),
        sa.Column("directory_path", _exact(255), server_default="", nullable=False),
        sa.Column("name", _exact(120), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["hubfile_id"],
            ["hubfiles.id"],
            name="fk_hubfile_alias_hubfile_id_hubfiles",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        # Also the index the foreign key and every lookup by file stand on.
        sa.UniqueConstraint(
            "hubfile_id", "directory_path", "name", name="uq_hubfile_alias_path"
        ),
    )


def downgrade():
    op.drop_table(TABLE)
