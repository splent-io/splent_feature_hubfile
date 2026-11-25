"""Where each file is in the storage, and what its checksum is (HF-3)

Revision ID: hubfile0002_storage
Revises: 7a0b63b5c8ee
Create Date: 2026-10-24 18:00:00.000000

A file was found by building its path, user_<owner>/dataset_<id>/uvl/
<directory_path>/<name>. It is kept under a key now (storage.py), and its
row says which: storage_key, empty for a file still in the old layout, which
is read from there until ``splent feature:hubfile storage-migrate`` moves it
and fills storage_status. checksum_algo says what ``checksum`` is, sha256 or
the md5 of version 2.0 and before, read off its shape here (DM-16), and
content_sha256 is filled as each content is stored or verified.
artifact_type is the kind of file (artifacts.py): uvl for a .uvl, whatever
the case of the extension, and file for anything else.

The downgrade drops them. Run ``storage-migrate --reverse`` first: a file
under a key is not where hubfile 0.4 looks for it.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "hubfile0002_storage"
down_revision = "7a0b63b5c8ee"
branch_labels = None
depends_on = None

TABLE = "hubfiles"
COLUMNS = (
    ("storage_key", sa.String(length=255)),
    ("storage_status", sa.String(length=16)),
    ("checksum_algo", sa.String(length=16)),
    ("content_sha256", sa.String(length=64)),
    ("artifact_type", sa.String(length=32)),
)


def upgrade():
    for name, kind in COLUMNS:
        op.add_column(TABLE, sa.Column(name, kind, nullable=True))

    connection = op.get_bind()
    rows = connection.execute(sa.text(f"SELECT id, name, checksum FROM {TABLE}")).all()
    for row in rows:
        checksum = (row.checksum or "").strip().lower()
        algo = None
        if len(checksum) in (32, 64) and all(c in "0123456789abcdef" for c in checksum):
            algo = "md5" if len(checksum) == 32 else "sha256"
        connection.execute(
            sa.text(
                f"UPDATE {TABLE} SET checksum_algo = :algo, artifact_type = :kind "
                "WHERE id = :id"
            ),
            {
                "algo": algo,
                "kind": "uvl" if (row.name or "").lower().endswith(".uvl") else "file",
                "id": row.id,
            },
        )


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column(TABLE, name)
