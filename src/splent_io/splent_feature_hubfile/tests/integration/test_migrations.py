"""hubfile0002_storage, hubfile0003_upload_sessions and hubfile0004_aliases
against the test database, up, down and up again.

Each test rebuilds the tables of this feature as 7a0b63b5c8ee left them,
fills them, and runs the migrations the way Alembic does. The tables go back
to what the models say when the test ends.
"""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from splent_framework.db import db
from splent_framework.fixtures.fixtures import _reset_db

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
# This feature's tables, and those of the features above that point at
# hubfiles, which go while the old ones are rebuilt.
TABLES = (
    "hubfile_alias",
    "staged_file",
    "upload_session",
    "hubfile_view_record",
    "hubfile_download_record",
    "hubfiles",
)
SHA256 = "a" * 64
MD5 = "b" * 32


def _load(filename):
    spec = importlib.util.spec_from_file_location(
        f"{filename[:-3]}_under_test", VERSIONS / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIRST = _load("7a0b63b5c8ee_splent_feature_hubfile.py")
STORAGE = _load("hubfile0002_storage.py")
UPLOADS = _load("hubfile0003_upload_sessions.py")
ALIASES = _load("hubfile0004_aliases.py")


def _run(module, step):
    # The ORM session lets go of the tables first, or MariaDB makes the
    # ALTER wait for it.
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(module, step)()
        connection.commit()


def _execute(sql, **params):
    with db.engine.begin() as connection:
        return connection.execute(sa.text(sql), params)


def _columns(table="hubfiles"):
    return {c["name"] for c in sa.inspect(db.engine).get_columns(table)}


def _tables():
    return set(sa.inspect(db.engine).get_table_names())


@pytest.fixture
def old_shape(test_app, make_user, make_dataset):
    """The tables as 7a0b63b5c8ee made them, with three files: a UVL model
    with a sha256, one with an md5 and its extension in capitals, and a
    text file with the seeds' checksum."""
    with test_app.app_context():
        _reset_db()
        dataset_id = make_dataset(make_user()).id
        db.session.remove()
        with db.engine.begin() as connection:
            connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=0"))
            for table in TABLES:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))
            connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=1"))
        _run(FIRST, "upgrade")
        for name, checksum in (
            ("a.uvl", SHA256),
            ("B.UVL", MD5),
            ("notes.txt", "checksum3"),
        ):
            _execute(
                "INSERT INTO hubfiles (name, directory_path, checksum, size, dataset_id) "
                "VALUES (:name, '', :checksum, 10, :dataset_id)",
                name=name,
                checksum=checksum,
                dataset_id=dataset_id,
            )
        yield
        db.session.remove()
        _reset_db()


def _rows():
    with db.engine.connect() as connection:
        return {
            row.name: (row.checksum_algo, row.artifact_type, row.storage_key)
            for row in connection.execute(
                sa.text(
                    "SELECT name, checksum_algo, artifact_type, storage_key FROM hubfiles"
                )
            )
        }


def test_the_storage_columns_come_and_go(old_shape):
    _run(STORAGE, "upgrade")

    assert {
        "storage_key",
        "storage_status",
        "checksum_algo",
        "content_sha256",
        "artifact_type",
    } <= _columns()
    assert _rows() == {
        "a.uvl": ("sha256", "uvl", None),
        "B.UVL": ("md5", "uvl", None),
        "notes.txt": (None, "file", None),
    }

    _run(STORAGE, "downgrade")
    assert "storage_key" not in _columns()
    assert _execute("SELECT COUNT(*) FROM hubfiles").scalar() == 3

    _run(STORAGE, "upgrade")
    assert _rows()["B.UVL"] == ("md5", "uvl", None)


def test_the_uploads_come_and_go(old_shape):
    _run(STORAGE, "upgrade")
    _run(UPLOADS, "upgrade")

    assert {"upload_session", "staged_file"} <= _tables()
    assert {"part", "storage_key", "artifact_type"} <= _columns("staged_file")
    user_id = _execute("SELECT id FROM user LIMIT 1").scalar()
    _execute(
        "INSERT INTO upload_session (id, user_id, created_at, expires_at) "
        "VALUES (:id, :user_id, NOW(), NOW())",
        id="c" * 32,
        user_id=user_id,
    )
    _execute(
        "INSERT INTO staged_file (upload_id, part, name, directory_path, size, "
        "checksum, artifact_type, created_at) "
        "VALUES (:id, 'p', 'a.uvl', '', 1, :checksum, 'uvl', NOW())",
        id="c" * 32,
        checksum=SHA256,
    )
    # An upload goes with its files.
    _execute("DELETE FROM upload_session")
    assert _execute("SELECT COUNT(*) FROM staged_file").scalar() == 0

    _run(UPLOADS, "downgrade")
    assert not {"upload_session", "staged_file"} & _tables()

    _run(UPLOADS, "upgrade")
    assert {"upload_session", "staged_file"} <= _tables()


def test_the_aliases_come_and_go(old_shape):
    _run(STORAGE, "upgrade")
    _run(UPLOADS, "upgrade")
    _run(ALIASES, "upgrade")

    assert "hubfile_alias" in _tables()
    file_id = _execute("SELECT id FROM hubfiles WHERE name = 'a.uvl'").scalar()
    for name in ("a.uvl", "A.uvl"):
        # Two names, byte for byte (utf8mb4_bin): the unique key keeps both.
        _execute(
            "INSERT INTO hubfile_alias (hubfile_id, directory_path, name, created_at) "
            "VALUES (:id, '', :name, NOW())",
            id=file_id,
            name=name,
        )
    with pytest.raises(sa.exc.IntegrityError):
        _execute(
            "INSERT INTO hubfile_alias (hubfile_id, directory_path, name, created_at) "
            "VALUES (:id, '', 'a.uvl', NOW())",
            id=file_id,
        )
    # An alias goes with its file.
    _execute("DELETE FROM hubfiles WHERE id = :id", id=file_id)
    assert _execute("SELECT COUNT(*) FROM hubfile_alias").scalar() == 0

    _run(ALIASES, "downgrade")
    assert "hubfile_alias" not in _tables()
    assert _execute("SELECT COUNT(*) FROM hubfiles").scalar() == 2

    _run(ALIASES, "upgrade")
    assert "hubfile_alias" in _tables()
