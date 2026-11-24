"""The storage inside a transaction: a committed row has its bytes, a rolled
back one leaves none, and a deleted dataset's files go to the trash once the
deletion commits (DL-2). A file still in the layout of hubfile 0.4 is read
from there."""

import io
import os
import zipfile

from splent_framework.db import db

from splent_io.splent_feature_dataset.models import DataSet
from splent_io.splent_feature_hubfile.models import Hubfile
from splent_io.splent_feature_hubfile.services import HubfileService
from splent_io.splent_feature_hubfile.storage import StorageService


def _source(storage, name="model.uvl", content="features\n    Root\n"):
    path = storage / name
    path.write_text(content)
    return str(path)


def test_a_stored_file_is_under_its_key_with_its_checksums(
    clean_database, storage, store, make_user, make_dataset
):
    dataset = make_dataset(make_user())
    source = _source(storage)

    hubfile = HubfileService().create_from_file(
        dataset.id, source, directory_path="sub"
    )
    db.session.commit()

    assert hubfile.storage_key == f"datasets/{dataset.id}/src/{hubfile.id}"
    assert hubfile.storage_status == "ok"
    assert hubfile.checksum_algo == "sha256"
    assert hubfile.content_sha256 == hubfile.checksum
    assert (store / hubfile.storage_key).read_text() == "features\n    Root\n"
    # The caller keeps its file.
    assert os.path.exists(source)
    assert hubfile.get_full_path() == str(store / hubfile.storage_key)


def test_a_rollback_takes_the_stored_file_away(
    clean_database, storage, store, make_user, make_dataset
):
    dataset = make_dataset(make_user())

    hubfile = HubfileService().create_from_file(dataset.id, _source(storage))
    key = hubfile.storage_key
    assert (store / key).exists()
    db.session.rollback()

    assert not (store / key).exists()
    assert Hubfile.query.count() == 0


def test_a_staged_file_leaves_its_upload_once_the_dataset_commits(
    clean_database, storage, store, make_user, make_dataset
):
    dataset = make_dataset(make_user())
    service = StorageService()
    service.backend.put("uploads/" + "a" * 32 + "/1", _source(storage))
    staged = type(
        "Staged",
        (),
        {
            "name": "m.uvl",
            "directory_path": "",
            "size": 18,
            "checksum": "c" * 64,
            "artifact_type": "uvl",
            "storage_key": "uploads/" + "a" * 32 + "/1",
        },
    )()

    hubfile = HubfileService().store_staged(dataset.id, staged)
    # Placed at once, a link of the staged file.
    assert (store / hubfile.storage_key).exists()
    assert (store / staged.storage_key).exists()
    db.session.commit()

    assert (store / hubfile.storage_key).exists()
    assert not (store / staged.storage_key).exists()


def test_a_deleted_file_goes_to_the_trash_with_what_was_derived_from_it(
    clean_database, storage, store, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    hubfile = make_hubfile(dataset)
    with StorageService().writing_derived(hubfile, "glencoe") as path:
        open(path, "w").write("{}")
    key = hubfile.storage_key

    db.session.delete(hubfile)
    db.session.rollback()
    assert (store / key).exists()

    db.session.delete(db.session.get(Hubfile, hubfile.id))
    db.session.commit()

    assert not (store / key).exists()
    trashed = {k.split("/", 2)[2] for k in StorageService().backend.keys("trash")}
    # With flamapy in the product, its other exports go along too.
    assert {f"derived/{hubfile.id}/glencoe", f"src/{hubfile.id}"} <= trashed
    for left in ("src", "derived"):
        prefix = f"datasets/{hubfile.dataset_id}/{left}"
        assert not any(StorageService().backend.keys(prefix))


def test_a_discarded_derived_artifact_is_no_longer_served(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    hubfile = make_hubfile(make_dataset(make_user()))
    with StorageService().writing_derived(hubfile, "dimacs") as path:
        open(path, "w").write("p cnf 1 0\n")

    assert StorageService().discard_derived(hubfile, "dimacs", ".cnf") is True
    assert not StorageService().has_derived(hubfile, "dimacs", ".cnf")
    assert StorageService().discard_derived(hubfile, "dimacs", ".cnf") is False


def test_a_derived_artifact_of_the_old_layout_is_discarded_where_it_is(
    clean_database, storage, store, make_user, make_dataset, make_legacy_hubfile
):
    hubfile = make_legacy_hubfile(make_dataset(make_user()), directory="nested")
    legacy = store / StorageService.legacy_derived_key(hubfile, "dimacs", ".cnf")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("p cnf 1 0\n")
    assert StorageService().has_derived(hubfile, "dimacs", ".cnf")

    assert StorageService().discard_derived(hubfile, "dimacs", ".cnf") is True
    assert not legacy.exists()
    assert not StorageService().has_derived(hubfile, "dimacs", ".cnf")


def test_a_discarded_dataset_goes_to_the_trash_once_the_deletion_commits(
    clean_database,
    storage,
    store,
    make_user,
    make_dataset,
    make_hubfile,
    make_legacy_hubfile,
):
    user = make_user()
    dataset = make_dataset(user, doi=None)
    make_hubfile(dataset)
    make_legacy_hubfile(dataset, name="old.uvl")
    dataset_id = dataset.id

    StorageService().discard_dataset(dataset)
    db.session.rollback()
    assert (store / "datasets" / str(dataset_id)).exists()

    StorageService().discard_dataset(dataset)
    db.session.delete(db.session.get(DataSet, dataset_id))
    db.session.commit()

    assert not (store / "datasets" / str(dataset_id)).exists()
    assert not (store / f"user_{user.id}" / f"dataset_{dataset_id}").exists()
    trash = sorted(os.listdir(store / "trash"))
    assert any(name.endswith(f"_dataset_{dataset_id}") for name in trash)
    assert any(name.endswith(f"_user_{user.id}_dataset_{dataset_id}") for name in trash)


def test_a_file_of_the_old_layout_is_read_where_it_is(
    test_client, storage, make_user, make_dataset, make_legacy_hubfile
):
    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        hubfile = make_legacy_hubfile(dataset, directory="nested", content="old one")
        file_id = hubfile.id

        assert hubfile.storage_key is None
        assert StorageService().read_text(hubfile) == "old one"

    assert test_client.get(f"/hubfiles/raw/{file_id}/model.uvl").data == b"old one"
    assert (
        test_client.get("/doi/10.1234/test1/files/raw/nested/model.uvl/").data
        == b"old one"
    )


def test_a_replaced_content_takes_a_key_of_its_own_and_the_old_one_goes(
    clean_database, storage, store, make_user, make_dataset, make_hubfile, takes_models
):
    hubfile = make_hubfile(make_dataset(make_user(), doi=None), content="first")
    old_key = hubfile.storage_key
    replacement = _source(storage, "new.uvl", "second")

    HubfileService().replace_content(hubfile, replacement)
    assert hubfile.storage_key != old_key
    db.session.rollback()
    hubfile = db.session.get(Hubfile, hubfile.id)
    assert hubfile.storage_key == old_key
    assert (store / old_key).read_text() == "first"

    HubfileService().replace_content(hubfile, replacement)
    db.session.commit()

    assert (store / hubfile.storage_key).read_text() == "second"
    assert not (store / old_key).exists()
    assert hubfile.size == len("second")


def test_the_archive_of_a_dataset_comes_from_its_rows(
    clean_database,
    storage,
    make_user,
    make_dataset,
    make_hubfile,
    isolated_artifacts,
    monkeypatch,
    test_app,
):
    isolated_artifacts.register_artifact_type(
        "uvl", "UVL model", extensions="UVL_EXTENSIONS", max_size="UVL_MAX_SIZE"
    )
    monkeypatch.setitem(test_app.config, "UVL_EXTENSIONS", [".uvl"])
    monkeypatch.setitem(test_app.config, "UVL_MAX_SIZE", 1024)
    isolated_artifacts.register_derived_format("glencoe", ".json", "uvl")
    dataset = make_dataset(make_user())
    root = make_hubfile(dataset, name="a.uvl", content="A")
    make_hubfile(dataset, name="b.uvl", content="B", directory="sub/dir")
    with StorageService().writing_derived(root, "glencoe") as path:
        open(path, "w").write("{}")
    # Something no row names, which no archive carries.
    StorageService().backend.put(
        f"datasets/{dataset.id}/src/999", _source(storage, "x.uvl", "stray")
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        written = StorageService().write_archive(archive, dataset, prefix="d/")

    with zipfile.ZipFile(buffer) as archive:
        names = archive.namelist()
        assert archive.read("d/uvl/sub/dir/b.uvl") == b"B"
    assert written == 3
    assert names[:2] == ["d/uvl/a.uvl", "d/uvl/sub/dir/b.uvl"]
    assert "d/glencoe/a.json" in names
