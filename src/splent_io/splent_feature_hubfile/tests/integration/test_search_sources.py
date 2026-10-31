"""The files of the published datasets as a public source of the framework's
search (search_sources.py), built from a real database.

Only the files of the version a lineage shows: a file of a draft, of a
dataset withdrawn or of a version a newer one replaced is never indexed.
The signals of a dataset's life keep the search in step through the search
feature's service, asked for by name: ``search`` stands in for it and keeps
what it is sent, as an index would.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from splent_framework.db import db

from splent_io.splent_feature_hubfile import search_sources


@pytest.fixture
def search(test_app, monkeypatch):
    """The search feature's service, as hubfile asks for it by name: one that
    keeps the documents it is sent, by source and id, as an index would
    (``held``), and what it was asked (``asked``). ``broken`` makes it fail
    as a node that is down does."""
    from splent_framework.search import search_document
    from splent_framework.services.service_locator import register_service

    index = SimpleNamespace(held={}, asked=[], broken=False)

    class FakeSearch:
        def _answer(self, *asked):
            index.asked.append(asked)
            if index.broken:
                raise RuntimeError("the search node is down")

        def index_item(self, source_key, item):
            self._answer("index", source_key, item.id)
            document = search_document(source_key, item)
            if document is None:
                return False
            index.held[(source_key, document["id"])] = document
            return True

        def remove_item(self, source_key, doc_id):
            self._answer("remove", source_key, doc_id)
            return index.held.pop((source_key, doc_id), None) is not None

        def remove_matching(self, source_key, field_name, value):
            self._answer("remove_matching", source_key, field_name, value)
            gone = [
                key
                for key, document in index.held.items()
                if key[0] == source_key and document.get(field_name) == value
            ]
            for key in gone:
                del index.held[key]
            return len(gone)

    def documents(source_key="hubfile"):
        return {key[1]: doc for key, doc in index.held.items() if key[0] == source_key}

    index.documents = documents
    monkeypatch.setattr(
        test_app, "splent_services", dict(getattr(test_app, "splent_services", {}))
    )
    register_service(test_app, "SearchService", FakeSearch)
    return index


@pytest.fixture
def stored(make_hubfile):
    """A file stored as a file of the dataset, without the domain features
    processing it after the commit (their tasks are theirs to test)."""

    def _store(dataset, name="model.uvl"):
        with patch("splent_io.splent_feature_hubfile.tasks.run_task"):
            return make_hubfile(dataset, name=name)

    return _store


@pytest.fixture
def new_version():
    """A new version of a published dataset, published: what dataset's
    lineage does once the version draft is published, without its
    provider."""
    from splent_io.splent_feature_dataset.models import DataSet, DSMetaData

    def _publish(dataset, doi):
        meta = DSMetaData(
            title=dataset.ds_meta_data.title,
            description=dataset.ds_meta_data.description,
            publication_type=dataset.ds_meta_data.publication_type,
            dataset_doi=doi,
        )
        db.session.add(meta)
        db.session.flush()
        version = DataSet(
            user_id=dataset.user_id,
            ds_meta_data_id=meta.id,
            dataset_origin_id=dataset.id,
            dataset_version=(dataset.dataset_version or 1) + 1,
        )
        db.session.add(version)
        db.session.commit()
        return version

    return _publish


def _withdraw(dataset):
    from splent_io.splent_feature_dataset.services import DataSetService

    return DataSetService().withdraw(dataset, "Requested by its authors")


# ── The document ─────────────────────────────────────────────────────────────


def test_a_file_of_a_published_dataset_is_a_document(
    test_app, clean_database, storage, make_user, make_dataset, stored
):
    from splent_framework.urls import site_root

    dataset = make_dataset(make_user())
    hubfile = stored(dataset, name="pizza.uvl")

    doc = search_sources.document(hubfile)
    with test_app.test_request_context("/"):
        shown = search_sources.present(dict(doc))
        root = site_root()

    assert (doc["id"], doc["type"]) == (f"hubfile-{hubfile.id}", "hubfile")
    assert (doc["hubfile_id"], doc["filename"]) == (hubfile.id, "pizza.uvl")
    assert doc["dataset_title"] == "Test dataset"
    assert doc["url"] == "/doi/10.1234/test1/files/pizza.uvl"
    assert doc["dataset_id"] == doc["lineage_id"] == dataset.id
    assert doc["size_bytes"] == hubfile.size > 0
    assert (doc["doi"], doc["pid_scheme"], doc["identifier_label"]) == (
        "10.1234/test1",
        "doi",
        "DOI",
    )
    # Its kind, as the hub's registry of file types names it.
    assert doc["artifact_type"] and doc["type_label"]
    # What a page shows: the file's own id, its dataset's landing.
    assert shown["id"] == hubfile.id
    assert shown["dataset_doi"] == f"{root}{doc['landing_path']}"
    assert [f.id for f in search_sources.items()] == [hubfile.id]


def test_the_files_of_a_draft_are_not_indexed(
    clean_database, storage, make_user, make_dataset, stored, search
):
    draft = make_dataset(make_user(), doi=None)
    hubfile = stored(draft)

    search_sources.index_files_of(draft)

    assert search_sources.document(hubfile) is None
    assert list(search_sources.items()) == []
    assert search.held == {}


def test_the_files_indexed_are_those_of_the_version_shown(
    test_app,
    clean_database,
    storage,
    make_user,
    make_dataset,
    stored,
    new_version,
    search,
):
    """The files of the version before leave the search when a new one is
    published, and those of the new one come in."""
    from splent_io.splent_feature_dataset.signals import dataset_published

    first = make_dataset(make_user(), doi="10.1234/v1")
    old = stored(first, name="old.uvl")
    search_sources.index_files_of(first)
    assert list(search.documents()) == [f"hubfile-{old.id}"]
    second = new_version(first, "10.1234/v2")
    new = stored(second, name="new.uvl")

    dataset_published.send(test_app, dataset=second)

    assert list(search.documents()) == [f"hubfile-{new.id}"]
    assert search_sources.document(old) is None
    assert [f.id for f in search_sources.items()] == [new.id]


def test_a_withdrawn_newest_version_brings_back_the_files_before(
    clean_database, storage, make_user, make_dataset, stored, new_version, search
):
    first = make_dataset(make_user(), doi="10.1234/v1")
    old = stored(first, name="old.uvl")
    second = new_version(first, "10.1234/v2")
    stored(second, name="new.uvl")
    search_sources.index_files_of(second)

    _withdraw(second)

    assert list(search.documents()) == [f"hubfile-{old.id}"]


def test_the_files_of_a_withdrawn_dataset_leave_the_search(
    clean_database, storage, make_user, make_dataset, stored, search
):
    dataset = make_dataset(make_user())
    hubfile = stored(dataset)
    search_sources.index_files_of(dataset)
    assert search.documents()

    _withdraw(dataset)

    assert search.documents() == {}
    assert search_sources.document(hubfile) is None


def test_a_deleted_dataset_takes_its_files_out(
    test_app, clean_database, storage, make_user, make_dataset, stored, search
):
    from splent_io.splent_feature_dataset.signals import dataset_deleted

    user = make_user()
    dataset = make_dataset(user)
    stored(dataset)
    search_sources.index_files_of(dataset)

    dataset_deleted.send(test_app, dataset_id=dataset.id, user_id=user.id)

    assert search.documents() == {}


def test_an_identifier_of_the_hubs_own_is_no_doi(
    test_app, clean_database, storage, make_user, make_dataset, stored
):
    """A file of a dataset published on the hub (local_publication's) holds
    its identifier under pid, and its page links no DOI."""
    from splent_io.splent_feature_dataset.models import DatasetStatus

    dataset = make_dataset(make_user(), doi=None)
    hubfile = stored(dataset, name="readings.csv")
    dataset.pid, dataset.pid_scheme = dataset.public_id, "local"
    dataset.status = DatasetStatus.PUBLISHED.value
    db.session.commit()

    doc = search_sources.document(hubfile)
    with test_app.test_request_context("/"):
        shown = search_sources.present(dict(doc))

    assert doc["doi"] is None
    assert (doc["pid"], doc["pid_scheme"], doc["identifier_label"]) == (
        dataset.public_id,
        "local",
        "ID",
    )
    assert shown["dataset_doi"] is None and shown["identifier_label"] == "ID"


def test_a_search_outage_does_not_fail_the_change(
    test_app, clean_database, storage, make_user, make_dataset, stored, search
):
    from splent_io.splent_feature_dataset.signals import dataset_published

    dataset = make_dataset(make_user())
    stored(dataset)
    search.broken = True

    dataset_published.send(test_app, dataset=dataset)
    search_sources.forget_files_of(dataset.id)

    assert search.asked and search.held == {}


# ── What the source registers ────────────────────────────────────────────────


def test_the_kind_of_file_is_a_facet_named_as_the_registry_names_it(test_app):
    from splent_framework.search import TERMS, get_search_facet, get_search_source

    from splent_io.splent_feature_hubfile import artifacts

    facet = get_search_facet("artifact_type")
    kinds = list(artifacts._types)

    assert get_search_source("hubfile")["public"]
    assert (facet.kind, facet.field, facet.sources) == (
        TERMS,
        "artifact_type",
        ("hubfile",),
    )
    for name in kinds:
        label = artifacts.get_type(name).label
        assert facet.label_of(name) == label[:1].upper() + label[1:]
    assert facet.label_of("nothing-registered") == "Nothing-registered"
