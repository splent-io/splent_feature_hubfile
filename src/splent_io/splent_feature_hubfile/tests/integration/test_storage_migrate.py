"""storage-migrate: the files of the layout of hubfile 0.4 move to their
keys, checked against their rows, dataset by dataset; a dry run touches
nothing; a second run finds nothing to do; a run cut short is picked up; a
mirror of the old layout is linked in; and --reverse takes it all back."""

import hashlib
import os

import pytest
from click.testing import CliRunner
from splent_framework.db import db

from splent_io.splent_feature_hubfile.commands import storage_migrate
from splent_io.splent_feature_hubfile.models import Hubfile


@pytest.fixture
def run(test_app):
    def _run(*args):
        result = CliRunner().invoke(storage_migrate, list(args), catch_exceptions=False)
        assert result.exit_code == 0, result.output
        return result.output

    return _run


@pytest.fixture
def old_layout(
    clean_database, storage, store, make_user, make_dataset, make_legacy_hubfile
):
    """Two datasets of two accounts as hubfile 0.4 left them, with a file of
    each kind: verified, of another size, with an md5, with the seeds'
    checksum, gone, and a derived format beside one."""
    owner, other = make_user(), make_user("other@example.com")
    first = make_dataset(owner)
    second = make_dataset(other, doi="10.1234/test2", title="Second")
    files = {
        "ok": make_legacy_hubfile(first, name="a.uvl", directory="sub"),
        "md5": make_legacy_hubfile(
            first,
            name="b.uvl",
            content="md5 era",
            checksum=hashlib.md5(b"md5 era").hexdigest(),
        ),
        "seed": make_legacy_hubfile(second, name="file1.uvl", checksum="checksum1"),
        "mismatch": make_legacy_hubfile(second, name="c.uvl"),
        "missing": make_legacy_hubfile(second, name="d.uvl"),
    }
    folder = store / f"user_{other.id}" / f"dataset_{second.id}"
    (folder / "uvl" / "c.uvl").write_text("features\n    Root\n" + "x")
    files["mismatch"].size = os.path.getsize(folder / "uvl" / "c.uvl") - 1
    os.remove(folder / "uvl" / "d.uvl")
    glencoe = store / f"user_{owner.id}" / f"dataset_{first.id}" / "glencoe" / "sub"
    glencoe.mkdir(parents=True)
    (glencoe / "a.json").write_text("{}")
    stray = store / f"user_{owner.id}" / f"dataset_{first.id}" / "uvl" / "nobody.uvl"
    stray.write_text("no row names me")
    db.session.commit()
    return {name: hubfile.id for name, hubfile in files.items()}, (owner, first)


def _row(hubfile_id):
    db.session.expire_all()
    return db.session.get(Hubfile, hubfile_id)


def test_a_dry_run_says_what_would_move_and_moves_nothing(
    run, old_layout, store, flamapy_formats
):
    ids, _ = old_layout
    before = sorted(str(path.relative_to(store)) for path in store.rglob("*"))

    output = run("--dry-run", "-v")

    assert "5 files: would move 4 (2 ok, 1 mismatch, 1 unverified), 0 already" in output
    assert "1 missing" in output
    assert "1 files of the old layout belong to no file of a dataset" in output
    assert "nobody.uvl" in output
    assert sorted(str(path.relative_to(store)) for path in store.rglob("*")) == before
    assert all(_row(hubfile_id).storage_key is None for hubfile_id in ids.values())


def test_the_files_move_to_their_keys_checked_against_their_rows(
    run, old_layout, store, flamapy_formats
):
    ids, (owner, first) = old_layout

    output = run()

    assert "5 files: moved 4 (2 ok, 1 mismatch, 1 unverified)" in output
    ok = _row(ids["ok"])
    assert ok.storage_key == f"datasets/{first.id}/src/{ok.id}"
    assert (ok.storage_status, ok.checksum_algo) == ("ok", "sha256")
    assert (store / ok.storage_key).read_text() == "features\n    Root\n"
    assert (store / f"datasets/{first.id}/derived/{ok.id}/glencoe").read_text() == "{}"
    md5 = _row(ids["md5"])
    assert (md5.storage_status, md5.checksum_algo) == ("ok", "md5")
    assert md5.content_sha256 == hashlib.sha256(b"md5 era").hexdigest()
    assert _row(ids["seed"]).storage_status == "unverified"
    assert _row(ids["mismatch"]).storage_status == "mismatch"
    missing = _row(ids["missing"])
    assert (missing.storage_key, missing.storage_status) == (None, "missing")
    # What no row names stays, for an operator; the rest of the folder goes.
    legacy = store / f"user_{owner.id}" / f"dataset_{first.id}"
    assert [str(p.relative_to(legacy)) for p in legacy.rglob("*") if p.is_file()] == [
        "uvl/nobody.uvl"
    ]


def test_a_second_run_has_nothing_to_move(run, old_layout):
    run()

    output = run()

    assert (
        "moved 0 (0 ok, 0 mismatch, 0 unverified), 4 already under their key, 1 missing"
        in output
    )


def test_a_run_cut_short_is_picked_up(run, old_layout, store):
    ids, (_, first) = old_layout
    hubfile = _row(ids["ok"])
    key = store / f"datasets/{first.id}/src/{hubfile.id}"
    key.parent.mkdir(parents=True)
    old = store / f"user_{first.user_id}/dataset_{first.id}/uvl/sub/a.uvl"
    os.replace(old, key)  # moved, and the commit never came

    run("--dataset", str(first.id))

    assert _row(ids["ok"]).storage_key == f"datasets/{first.id}/src/{hubfile.id}"
    assert _row(ids["ok"]).storage_status == "ok"


def test_a_mirror_of_the_old_layout_is_linked_in_and_stays(
    run, old_layout, store, storage
):
    ids, (_, first) = old_layout
    mirror = store / ".legacy_mirror"
    mirror.mkdir()
    os.rename(store / f"user_{first.user_id}", mirror / f"user_{first.user_id}")

    run("--dataset", str(first.id), "--source", str(mirror), "--link")

    ok = _row(ids["ok"])
    source = mirror / f"user_{first.user_id}/dataset_{first.id}/uvl/sub/a.uvl"
    assert source.exists()
    assert os.stat(source).st_ino == os.stat(store / ok.storage_key).st_ino


def test_reverse_takes_every_file_back(run, old_layout, store):
    ids, (owner, first) = old_layout
    run()

    output = run("--reverse")

    assert "4 files went back to the old layout; 0 stay" in output
    ok = _row(ids["ok"])
    assert ok.storage_key is None
    assert (store / f"user_{owner.id}/dataset_{first.id}/uvl/sub/a.uvl").exists()
    assert (store / f"user_{owner.id}/dataset_{first.id}/glencoe/sub/a.json").exists()


def test_a_real_run_needs_the_columns(clean_database, monkeypatch):
    from splent_io.splent_feature_hubfile import commands

    monkeypatch.setattr(commands, "_has_storage_columns", lambda: False)
    result = CliRunner().invoke(storage_migrate, [])

    assert result.exit_code != 0
    assert "run this release's migrations first" in result.output


@pytest.fixture
def flamapy_formats(isolated_artifacts):
    """The derived formats flamapy registers, which the move takes along."""
    isolated_artifacts.register_derived_format("glencoe", ".json", "uvl")
    return isolated_artifacts


def test_a_dataset_is_settled_in_the_callers_transaction(old_layout, store):
    """What a transfer does before it changes the owner the old layout
    names: the files go to their keys, and back if the transaction rolls
    back."""
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_hubfile.storage import StorageService

    ids, (owner, first) = old_layout
    old = store / f"user_{owner.id}/dataset_{first.id}/uvl/sub/a.uvl"

    StorageService().settle_dataset(db.session.get(DataSet, first.id))
    assert not old.exists()
    db.session.rollback()

    assert old.exists()
    assert _row(ids["ok"]).storage_key is None

    StorageService().settle_dataset(db.session.get(DataSet, first.id))
    db.session.commit()

    assert _row(ids["ok"]).storage_key == f"datasets/{first.id}/src/{ids['ok']}"
    assert not old.exists()


def test_a_file_at_the_key_that_is_not_the_rows_is_not_taken(run, old_layout, store):
    """Something else wrote to the key (a test of another database, say): it
    is not a run cut short, and the row keeps no key."""
    ids, (_, first) = old_layout
    old = store / f"user_{first.user_id}/dataset_{first.id}/uvl/sub/a.uvl"
    os.remove(old)
    stray = store / f"datasets/{first.id}/src/{ids['ok']}"
    stray.parent.mkdir(parents=True)
    stray.write_text("someone else's")

    planned = run("--dry-run", "--dataset", str(first.id))
    output = run("--dataset", str(first.id))

    assert "1 files have another file at their key" in planned
    assert "1 files have another file at their key" in output
    row = _row(ids["ok"])
    assert (row.storage_key, row.storage_status) == (None, "conflict")
    assert stray.read_text() == "someone else's"
