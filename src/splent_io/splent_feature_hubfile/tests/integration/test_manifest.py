"""What a publication deposits (PB-7): a manifest of the dataset's rows, in
a fixed order, written to an archive that is the same bytes for the same
files, whole or not at all. Replacing a file lets go of what was derived
from its old content."""

import hashlib
import os
import zipfile

import pytest
from splent_framework.db import db

from splent_io.splent_feature_hubfile.services import HubfileService
from splent_io.splent_feature_hubfile.storage import (
    ARCHIVE_TIME,
    Manifest,
    ManifestEntry,
    StorageService,
)


@pytest.fixture
def summaries(takes_models):
    """The "model" type of takes_models, from which a "summary" (.txt) is
    derived."""
    takes_models.register_derived_format("summary", ".txt", "model")
    return takes_models


def _sha(path) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_the_manifest_lists_the_rows_by_path_with_their_keys(
    clean_database, storage, takes_models, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    second = make_hubfile(dataset, name="b.uvl", content="features\n    B\n")
    first = make_hubfile(dataset, name="a.uvl", directory="sub")

    manifest = StorageService().manifest(dataset)

    assert [entry.path for entry in manifest.entries] == [
        "models/b.uvl",
        "models/sub/a.uvl",
    ]
    assert [entry.key for entry in manifest.entries] == [
        second.storage_key,
        first.storage_key,
    ]
    assert manifest.entries[0].size == second.size
    assert manifest.entries[0].sha256 == second.content_sha256
    assert manifest.absent == manifest.missing == ()


def test_the_archive_holds_the_rows_and_nothing_left_in_the_folder(
    clean_database, storage, store, takes_models, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    make_hubfile(dataset, name="a.uvl")
    # What a crash left next to the dataset's files is no file of it.
    (store / f"datasets/{dataset.id}/src/999").write_text("left behind")
    path = storage / "deposit.zip"

    service = StorageService()
    service.write_manifest(service.manifest(dataset), str(path))

    with zipfile.ZipFile(path) as archive:
        assert archive.namelist() == ["models/a.uvl"]
        assert archive.read("models/a.uvl") == b"features\n    Root\n"
        assert archive.getinfo("models/a.uvl").date_time == ARCHIVE_TIME


def test_the_same_files_make_the_same_archive(
    clean_database, storage, takes_models, make_user, make_dataset, make_hubfile
):
    """Byte for byte, whatever order the rows were made in and whenever the
    archive is written."""
    one = make_dataset(make_user())
    make_hubfile(one, name="a.uvl")
    make_hubfile(one, name="b.uvl", content="features\n    B\n")
    other = make_dataset(make_user("grace@example.com"), doi="10.1234/test2")
    make_hubfile(other, name="b.uvl", content="features\n    B\n")
    make_hubfile(other, name="a.uvl")
    service = StorageService()

    paths = []
    for index, dataset in enumerate((one, one, other)):
        path = storage / f"deposit{index}.zip"
        service.write_manifest(service.manifest(dataset), str(path))
        paths.append(path)

    assert len({_sha(path) for path in paths}) == 1


def test_a_file_the_store_does_not_have_is_absent(
    clean_database, storage, store, takes_models, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    hubfile = make_hubfile(dataset, name="a.uvl")
    os.remove(store / hubfile.storage_key)

    manifest = StorageService().manifest(dataset)

    assert manifest.entries == ()
    assert manifest.absent == ("models/a.uvl",)


def test_what_is_derived_goes_in_once_it_is_made(
    clean_database, storage, summaries, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    hubfile = make_hubfile(dataset, name="a.uvl", directory="sub")
    service = StorageService()

    assert service.manifest(dataset).missing == ()
    assert service.manifest(dataset, derived=True).missing == ("summary/sub/a.txt",)

    with service.writing_derived(hubfile, "summary") as path:
        open(path, "w").write("one root")

    manifest = service.manifest(dataset, derived=True)
    assert manifest.missing == ()
    assert [entry.path for entry in manifest.entries] == [
        "models/sub/a.uvl",
        "summary/sub/a.txt",
    ]
    assert service.manifest(dataset).entries == manifest.entries[:1]


def test_the_archive_is_written_whole_or_not_at_all(storage, test_app):
    """One entry it cannot read, and there is no archive at the path, nor
    anything half written next to it."""
    with test_app.app_context():
        service = StorageService()
        service.backend.put("datasets/1/src/1", str(_text(storage, "a")))
        manifest = Manifest(
            entries=(
                ManifestEntry("models/a.uvl", "datasets/1/src/1"),
                ManifestEntry("models/b.uvl", "datasets/1/src/2"),
            )
        )
        target = storage / "out" / "deposit.zip"
        os.makedirs(target.parent)

        with pytest.raises(OSError):
            service.write_manifest(manifest, str(target))

        assert os.listdir(target.parent) == []


def _text(storage, name):
    path = storage / f"{name}.txt"
    path.write_text(name)
    return path


def test_replacing_a_file_lets_go_of_what_was_derived_from_it(
    clean_database, storage, store, summaries, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user(), doi=None)
    hubfile = make_hubfile(dataset, name="a.uvl")
    service = StorageService()
    with service.writing_derived(hubfile, "summary") as path:
        open(path, "w").write("from the old content")
    derived = store / service.derived_key(hubfile, "summary")
    replacement = storage / "new.uvl"
    replacement.write_text("features\n    New\n")

    HubfileService().replace_content(hubfile, str(replacement))
    # Until the replacement commits, the old content and what came of it stay.
    assert derived.exists()
    db.session.commit()

    assert not derived.exists()
    assert service.manifest(dataset, derived=True).missing == ("summary/a.txt",)
