"""A file copied into another dataset, and a file taken out of its dataset.

dataset's new version starts as a copy of every file of the version it
comes from, and its owner then adds, replaces and removes files before
publishing it (DL-4). A copy has the content and what was derived from it
under keys of its own, and runs the type's handlers as any file that joins
a dataset does; a file removed runs the type's removal handlers, so what
the type made of it on its way in goes with it, and its content goes to
the trash once the removal commits.
"""

import os

from splent_framework.db import db

from splent_io.splent_feature_hubfile.models import Hubfile
from splent_io.splent_feature_hubfile.services import HubfileService
from splent_io.splent_feature_hubfile.storage import StorageService


def _content(hubfile) -> str:
    return StorageService().read_text(hubfile)


def test_a_copy_has_the_content_under_a_key_of_its_own(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    user = make_user()
    origin = make_dataset(user)
    version = make_dataset(user, doi=None, title="Version 2")
    hubfile = make_hubfile(origin, name="Modelo ñ.uvl", directory="sub/dir")

    copy = HubfileService().copy_into(version.id, hubfile)
    db.session.commit()

    assert copy.dataset_id == version.id
    assert (copy.name, copy.directory_path) == ("Modelo ñ.uvl", "sub/dir")
    assert (copy.size, copy.checksum, copy.content_sha256) == (
        hubfile.size,
        hubfile.checksum,
        hubfile.content_sha256,
    )
    assert copy.artifact_type == hubfile.artifact_type
    assert copy.storage_key == f"datasets/{version.id}/src/{copy.id}"
    assert copy.storage_key != hubfile.storage_key
    assert _content(copy) == _content(hubfile) == "features\n    Root\n"
    # The two are apart: the copy's content goes without the original's.
    os.remove(StorageService().local_path(copy))
    assert _content(hubfile) == "features\n    Root\n"


def test_a_copy_takes_what_was_derived_from_the_file(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    user = make_user()
    origin = make_dataset(user)
    version = make_dataset(user, doi=None, title="Version 2")
    hubfile = make_hubfile(origin)
    files = StorageService()
    # A format of the test's own: uvl, when the product has it, makes its
    # formats again once the copy commits.
    with files.writing_derived(hubfile, "sample") as path:
        with open(path, "w") as handle:
            handle.write("{}")

    copy = HubfileService().copy_into(version.id, hubfile)
    db.session.commit()

    key = files.derived_key(copy, "sample")
    assert key == f"datasets/{version.id}/derived/{copy.id}/sample"
    with files.backend.open(key) as handle:
        assert handle.read() == b"{}"


def test_a_copy_rolled_back_leaves_nothing(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    user = make_user()
    origin = make_dataset(user)
    version_id = make_dataset(user, doi=None, title="Version 2").id
    hubfile = make_hubfile(origin)

    copy = HubfileService().copy_into(version_id, hubfile)
    key = copy.storage_key
    assert StorageService().backend.exists(key)
    db.session.rollback()

    assert not StorageService().backend.exists(key)
    assert Hubfile.query.filter_by(dataset_id=version_id).count() == 0


def test_a_copy_runs_the_handlers_of_its_type(
    clean_database, storage, takes_models, make_user, make_dataset, tmp_path
):
    ran = []
    takes_models.register_ingest_handler("model", lambda file: ran.append(file.id))
    user = make_user()
    origin = make_dataset(user)
    version = make_dataset(user, doi=None, title="Version 2")
    path = tmp_path / "m.uvl"
    path.write_text("features\n    Root\n")
    hubfile = HubfileService().store_file(origin.id, str(path), artifact_type="model")
    db.session.commit()

    copy = HubfileService().copy_into(version.id, hubfile)
    db.session.commit()

    assert ran == [hubfile.id, copy.id]


def test_a_file_removed_leaves_its_dataset_and_runs_the_removal_handlers(
    clean_database, storage, takes_models, make_user, make_dataset, tmp_path
):
    removed = []
    takes_models.register_removal_handler("model", lambda file: removed.append(file.id))
    dataset = make_dataset(make_user(), doi=None)
    path = tmp_path / "m.uvl"
    path.write_text("features\n    Root\n")
    service = HubfileService()
    kept = service.store_file(
        dataset.id, str(path), name="kept.uvl", artifact_type="model"
    )
    gone = service.store_file(
        dataset.id, str(path), name="gone.uvl", artifact_type="model"
    )
    db.session.commit()
    gone_id, local = gone.id, StorageService().local_path(gone)

    service.remove(gone)
    db.session.commit()

    assert removed == [gone_id]
    assert [file.id for file in dataset.files()] == [kept.id]
    assert db.session.get(Hubfile, gone_id) is None
    # Its content went to the trash once the removal committed.
    assert not os.path.exists(local)
    assert os.path.exists(StorageService().local_path(kept))


def test_a_removal_rolled_back_keeps_the_file(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user(), doi=None)
    hubfile = make_hubfile(dataset)
    hubfile_id, local = hubfile.id, StorageService().local_path(hubfile)

    HubfileService().remove(hubfile)
    db.session.rollback()

    assert db.session.get(Hubfile, hubfile_id) is not None
    assert os.path.exists(local)
