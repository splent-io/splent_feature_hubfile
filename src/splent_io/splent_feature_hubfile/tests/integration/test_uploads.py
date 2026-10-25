"""Uploads under way, by upload_id (HF-4), and the checks on the way in
(HF-5): each upload is its own account's, a file the hub does not take is
refused with the reason and stages nothing, a ZIP keeps its folders, the
dataset takes the parts it names and nothing else, and what expires is
swept."""

import io
import os
import zipfile
from datetime import timedelta

import pytest
from splent_framework.db import db

from splent_io.splent_feature_hubfile.models import Hubfile, StagedFile, UploadSession
from splent_io.splent_feature_hubfile.uploads import (
    UploadError,
    UploadSessionService,
    clean_segment,
    new_upload_id,
    utcnow,
)

MODEL = b"features\n    Root\n"


def _zip(entries) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


@pytest.fixture
def uploads(clean_database, storage, takes_models):
    return UploadSessionService()


@pytest.fixture
def user(make_user):
    return make_user()


def test_an_upload_is_its_accounts_own(uploads, user, make_user):
    upload = uploads.open(user)
    db.session.commit()
    stranger = make_user("other@example.com")

    assert uploads.open(user, upload.id).id == upload.id
    for call in (uploads.open, uploads.owned):
        with pytest.raises(UploadError) as refused:
            call(stranger, upload.id)
        assert refused.value.status == 404
    with pytest.raises(UploadError) as refused:
        uploads.owned(user, "../../etc")
    assert refused.value.status == 404


def test_an_expired_upload_is_gone(uploads, user):
    upload = uploads.open(user, new_upload_id())
    upload.expires_at = utcnow() - timedelta(minutes=1)
    db.session.commit()

    with pytest.raises(UploadError) as refused:
        uploads.owned(user, upload.id)
    assert refused.value.status == 410


def test_a_file_the_hub_takes_is_staged_under_the_uploads_key(uploads, user, store):
    upload = uploads.open(user)

    [staged] = uploads.stage_bytes(upload, "p1", "Mödel.UVL", MODEL)
    db.session.commit()

    assert staged.name == "Mödel.UVL"
    assert staged.artifact_type == "model"
    assert staged.storage_key == f"uploads/{upload.id}/{staged.id}"
    assert (store / staged.storage_key).read_bytes() == MODEL
    assert staged.checksum == __import__("hashlib").sha256(MODEL).hexdigest()


@pytest.mark.parametrize(
    "name, data, message, status",
    [
        ("paper.pdf", b"%PDF", "paper.pdf is not a file this hub takes", 400),
        ("big.uvl", b"x" * 2048, "more than the 1 KB a test model may have", 413),
        ("big.zip", b"x" * (65 * 1024), "more than the 64 KB a ZIP may have", 413),
        ("broken.zip", b"not a zip", "broken.zip is not a ZIP that can be read", 400),
        ("x" * 121 + ".uvl", MODEL, "longer than the 120 characters", 400),
    ],
)
def test_a_file_the_hub_does_not_take_is_refused_and_stages_nothing(
    uploads, user, store, name, data, message, status
):
    upload = uploads.open(user)
    db.session.commit()

    with pytest.raises(UploadError) as refused:
        uploads.stage_bytes(upload, "p1", name, data)
    db.session.rollback()

    assert message in str(refused.value)
    assert refused.value.status == status
    assert StagedFile.query.count() == 0
    assert not (store / "uploads" / upload.id).exists() or not os.listdir(
        store / "uploads" / upload.id
    )


def test_a_file_its_type_refuses_shows_why(uploads, user, takes_models):
    takes_models.register_ingest_validator(
        "model",
        lambda path, name: []
        if b"Root" in open(path, "rb").read()
        else [f"{name}: no root"],
    )
    upload = uploads.open(user)

    with pytest.raises(UploadError, match="bad.uvl: no root"):
        uploads.stage_bytes(upload, "p1", "bad.uvl", b"features")
    assert uploads.stage_bytes(upload, "p2", "good.uvl", MODEL)


def test_a_zip_keeps_its_folders_and_drops_the_one_that_wraps_them(uploads, user):
    upload = uploads.open(user)
    data = _zip(
        {
            "models/a.uvl": MODEL,
            "models/sub/b.UVL": MODEL + b"    B\n",
            "models/README.md": b"not a model",
            "models/inner.zip": b"a zip in a zip is not unpacked",
        }
    )

    staged = uploads.stage_bytes(upload, "z1", "models.zip", data)

    assert sorted(file.relative_path for file in staged) == ["a.uvl", "sub/b.UVL"]
    assert {file.part for file in staged} == {"z1"}


def test_one_refused_file_refuses_the_whole_zip(uploads, user, takes_models):
    takes_models.register_ingest_validator(
        "model",
        lambda path, name: [f"{name}: empty"] if not os.path.getsize(path) else [],
    )
    upload = uploads.open(user)
    data = _zip({"a.uvl": MODEL, "dir/b.uvl": b"", "c.uvl": b"x" * 2048})

    with pytest.raises(UploadError) as refused:
        uploads.stage_bytes(upload, "z1", "models.zip", data)
    db.session.rollback()

    assert "dir/b.uvl: empty" in str(refused.value)
    assert "c.uvl is 2 KB" in str(refused.value)
    assert StagedFile.query.count() == 0


def test_a_hub_that_unpacks_no_zip_keeps_it_as_a_file(
    uploads, user, takes_models, monkeypatch, test_app
):
    """HUBFILE_UNPACK_ARCHIVES false: a ZIP is staged as it came, when a
    type takes it, and refused like any other file when none does."""
    monkeypatch.setitem(test_app.config, "HUBFILE_UNPACK_ARCHIVES", False)
    upload = uploads.open(user)
    data = _zip({"a.uvl": MODEL, "dir/b.uvl": MODEL})

    with pytest.raises(UploadError, match="models.zip is not a file this hub takes"):
        uploads.stage_bytes(upload, "z1", "models.zip", data)

    monkeypatch.setitem(test_app.config, "TEST_MODEL_EXTENSIONS", [".uvl", ".zip"])
    monkeypatch.setitem(test_app.config, "TEST_MODEL_MAX_SIZE", 64 * 1024)
    [staged] = uploads.stage_bytes(upload, "z2", "models.zip", data)

    assert (staged.relative_path, staged.size) == ("models.zip", len(data))


def test_a_zip_with_nothing_the_hub_takes_is_refused(uploads, user):
    upload = uploads.open(user)

    with pytest.raises(UploadError, match="holds no file this hub takes"):
        uploads.stage_bytes(upload, "z1", "docs.zip", _zip({"README.md": b"hi"}))


def test_a_zip_over_the_limits_of_hf2_names_itself(
    uploads, user, test_app, monkeypatch
):
    monkeypatch.setitem(test_app.config, "HUBFILE_MAX_FILES", 1)
    upload = uploads.open(user)

    with pytest.raises(UploadError, match=r"^many\.zip holds 2 files"):
        uploads.stage_bytes(
            upload, "z1", "many.zip", _zip({"a.uvl": MODEL, "b.uvl": MODEL})
        )


def test_a_part_is_staged_once_and_removed_whole(uploads, user, store):
    upload = uploads.open(user)
    uploads.stage_bytes(upload, "z1", "m.zip", _zip({"a.uvl": MODEL, "b.uvl": MODEL}))
    uploads.stage_bytes(upload, "p2", "c.uvl", MODEL)
    db.session.commit()

    with pytest.raises(UploadError, match="in the upload already"):
        uploads.stage_bytes(upload, "p2", "c.uvl", MODEL)
    assert uploads.remove_part(upload, "z1") == 2
    db.session.commit()

    assert [file.name for file in upload.files] == ["c.uvl"]
    assert len(os.listdir(store / "uploads" / upload.id)) == 1
    assert uploads.remove_part(upload, "nope") == 0


def test_the_dataset_takes_the_parts_its_form_names_and_the_upload_goes(
    uploads, user, store, make_dataset
):
    upload = uploads.open(user)
    uploads.stage_bytes(upload, "p1", "a.uvl", MODEL)
    uploads.stage_bytes(upload, "p2", "left-out.uvl", MODEL)
    db.session.commit()
    dataset = make_dataset(user, doi=None)

    upload, staged = uploads.manifest(user, upload.id, ["p1"])
    hubfiles = uploads.ingest(dataset, upload, staged)
    db.session.commit()

    assert [hubfile.name for hubfile in hubfiles] == ["a.uvl"]
    assert (store / hubfiles[0].storage_key).read_bytes() == MODEL
    assert db.session.get(UploadSession, upload.id) is None
    assert not (store / "uploads" / upload.id).exists()


def test_a_dataset_that_rolls_back_leaves_the_upload_as_it_was(
    uploads, user, store, make_dataset
):
    upload = uploads.open(user)
    uploads.stage_bytes(upload, "p1", "a.uvl", MODEL)
    db.session.commit()
    upload_id = upload.id
    dataset = make_dataset(user, doi=None)

    upload, staged = uploads.manifest(user, upload_id, ["p1"])
    [hubfile] = uploads.ingest(dataset, upload, staged)
    key = hubfile.storage_key
    db.session.rollback()

    assert Hubfile.query.count() == 0
    assert not (store / key).exists()
    upload = uploads.owned(user, upload_id)
    assert [file.name for file in upload.files] == ["a.uvl"]
    assert (store / upload.files[0].storage_key).exists()


def test_a_form_that_names_a_part_the_upload_lost_is_refused(uploads, user):
    upload = uploads.open(user)
    uploads.stage_bytes(upload, "p1", "a.uvl", MODEL)
    db.session.commit()

    with pytest.raises(UploadError, match="not in the upload any more"):
        uploads.manifest(user, upload.id, ["p1", "gone"])


def test_two_files_at_one_place_are_one_or_two(uploads, user, make_dataset):
    upload = uploads.open(user)
    uploads.stage_bytes(upload, "p1", "a.uvl", MODEL)
    uploads.stage_bytes(upload, "p2", "a.uvl", MODEL)
    uploads.stage_bytes(upload, "p3", "a.uvl", MODEL + b"    Other\n")
    db.session.commit()

    upload, staged = uploads.manifest(user, upload.id, ["p1", "p2", "p3"])
    hubfiles = uploads.ingest(make_dataset(user, doi=None), upload, staged)

    names = [hubfile.name for hubfile in hubfiles]
    assert len(names) == 2 and names[0] == "a.uvl"
    assert names[1].startswith("a_") and names[1].endswith(".uvl")


def test_the_sweep_takes_what_expired_and_what_has_no_row(
    uploads, user, store, make_user
):
    old = uploads.open(user)
    uploads.stage_bytes(old, "p1", "a.uvl", MODEL)
    old.expires_at = utcnow() - timedelta(hours=1)
    fresh = uploads.open(make_user("fresh@example.com"))
    uploads.stage_bytes(fresh, "p1", "b.uvl", MODEL)
    db.session.commit()
    orphan = store / "uploads" / ("f" * 32)
    orphan.mkdir(parents=True)
    os.utime(orphan, (0, 0))
    leftover = store / "tmp" / "20240101T000000-x"
    leftover.mkdir(parents=True)
    os.utime(leftover, (0, 0))
    old_id = old.id

    counted = uploads.sweep(dry_run=True)
    assert counted == {
        "uploads": 1,
        "staged_files": 1,
        "orphan_folders": 1,
        "temporaries": 1,
    }
    assert db.session.get(UploadSession, old_id) is not None

    assert uploads.sweep() == counted
    assert db.session.get(UploadSession, old_id) is None
    assert not (store / "uploads" / old_id).exists()
    assert not orphan.exists() and not leftover.exists()
    assert db.session.get(UploadSession, fresh.id) is not None


def test_opening_an_upload_sweeps_the_accounts_expired_ones(uploads, user, store):
    old = uploads.open(user)
    uploads.stage_bytes(old, "p1", "a.uvl", MODEL)
    old.expires_at = utcnow() - timedelta(hours=1)
    db.session.commit()
    old_id = old.id

    uploads.open(user)
    db.session.commit()

    assert db.session.get(UploadSession, old_id) is None
    assert not (store / "uploads" / old_id).exists()


@pytest.mark.parametrize(
    "value, cleaned",
    [
        ("model.uvl", "model.uvl"),
        ("Café modèle.uvl", "Café modèle.uvl"),
        ("a/b\\c.uvl", "a_b_c.uvl"),
        ("bad‮name.uvl", "badname.uvl"),
        ("line\nbreak.uvl", "linebreak.uvl"),
        ("..", ""),
    ],
)
def test_names_keep_their_letters_and_lose_what_would_make_them_lie(value, cleaned):
    assert clean_segment(value) == cleaned
