"""Hubfile services against a real database: creating files, the signals,
the repositories and the dataset's files backref."""

import os

import pytest
from splent_framework.db import db

from splent_io.splent_feature_dataset.models import DataSet
from splent_io.splent_feature_hubfile.models import Hubfile
from splent_io.splent_feature_hubfile.repositories import HubfileRepository
from splent_io.splent_feature_hubfile.services import (
    HubfileDownloadRecordService,
    HubfileService,
    HubfileViewRecordService,
)
from splent_io.splent_feature_hubfile.signals import (
    hubfile_created,
    hubfile_downloaded,
    hubfile_viewed,
)


def test_create_from_file_records_name_size_and_checksum(
    clean_database, storage, make_user, make_dataset, tmp_path
):
    dataset = make_dataset(make_user())
    path = tmp_path / "model.uvl"
    path.write_text("features\n    Root")

    hubfile = HubfileService().create_from_file(
        dataset.id, str(path), directory_path="sub"
    )
    db.session.commit()

    assert hubfile.id is not None
    assert hubfile.name == "model.uvl"
    assert hubfile.size == os.path.getsize(path)
    assert len(hubfile.checksum) == 64  # sha256
    assert hubfile.relative_path == "sub/model.uvl"


def test_create_from_file_raises_for_a_missing_file(clean_database):
    with pytest.raises(FileNotFoundError):
        HubfileService().create_from_file(1, "/nonexistent/model.uvl")


def test_creating_a_hubfile_announces_it_with_its_path(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    seen = []

    def listener(sender, hubfile_id, path):
        seen.append((hubfile_id, path))

    hubfile_created.connect(listener)
    try:
        hubfile = make_hubfile(dataset, name="a.uvl", directory="nested")
    finally:
        hubfile_created.disconnect(listener)

    assert seen == [(hubfile.id, hubfile.get_full_path())]
    # Its key, which names neither the owner nor the file; the file is
    # there when the signal comes.
    assert seen[0][1].endswith(
        os.path.join("datasets", str(dataset.id), "src", str(hubfile.id))
    )
    assert open(seen[0][1]).read() == "features\n    Root\n"


def test_the_dataset_lists_its_files(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    a = make_hubfile(dataset, name="a.uvl")
    b = make_hubfile(dataset, name="b.uvl")

    assert dataset.files() == [a, b]
    assert dataset.get_files_count() == 2
    assert dataset.get_file_total_size() == a.size + b.size


def test_deleting_a_dataset_deletes_its_files(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    dataset = make_dataset(make_user())
    make_hubfile(dataset)

    db.session.delete(db.session.get(DataSet, dataset.id))
    db.session.commit()

    assert Hubfile.query.count() == 0


def test_repository_lookups(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    user = make_user()
    dataset = make_dataset(user)
    a = make_hubfile(dataset, name="a.uvl")
    b = make_hubfile(dataset, name="b.uvl")
    repo = HubfileRepository()

    assert repo.get_by_ids([]) == []
    assert {h.id for h in repo.get_by_ids([a.id, b.id])} == {a.id, b.id}
    assert repo.get_owner_user_by_hubfile(a).id == user.id
    assert repo.get_dataset_by_hubfile(a).id == dataset.id
    assert HubfileService().get_path_by_hubfile(a) == a.get_full_path()


def test_view_url_needs_a_doi(
    clean_database, storage, make_user, make_dataset, make_hubfile
):
    user = make_user()
    public = make_hubfile(make_dataset(user), name="p.uvl")
    local = make_hubfile(make_dataset(user, doi=None), name="l.uvl")

    assert public.get_url() == "/doi/10.1234/test1/files/p.uvl"
    assert local.get_url() is None


def test_views_and_downloads_are_announced_once_per_visitor(
    clean_database, storage, make_user, make_dataset, make_hubfile, test_app
):
    hubfile = make_hubfile(make_dataset(make_user()))
    seen = []

    def on_view(sender, hubfile):
        seen.append(("view", hubfile.id))

    def on_download(sender, hubfile):
        seen.append(("download", hubfile.id))

    hubfile_viewed.connect(on_view)
    hubfile_downloaded.connect(on_download)
    try:
        for _ in range(2):
            with test_app.test_request_context(
                headers={"Cookie": "file_view_cookie=v; file_download_cookie=d"}
            ):
                HubfileViewRecordService().create_cookie(hubfile)
                HubfileDownloadRecordService().create_cookie(hubfile)
    finally:
        hubfile_viewed.disconnect(on_view)
        hubfile_downloaded.disconnect(on_download)

    assert seen == [("view", hubfile.id), ("download", hubfile.id)]
