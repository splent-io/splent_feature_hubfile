"""The files of the published datasets as a public source of the framework's
search.

Only the files of the version a lineage shows (dataset's search_sources), so
a file of a draft, of a dataset withdrawn or of a version a newer one
replaced is never indexed. A search feature indexes and browses them, and
explore draws them, without knowing what a file is; what the features that
know a file add (its feature model, its number of features) comes through
register_search_field over these documents.

The file's kind, as the hub's registry of file types names it, is a facet:
a hub of several types narrows by it. When a lineage changes, its files go
to the search again, through the search feature's service asked for by
name.
"""

from __future__ import annotations

import logging

from flask import current_app
from flask_babel import lazy_gettext as _l

from splent_framework.search import (
    TERMS,
    date,
    integer,
    keyword,
    register_search_facet,
    register_search_source,
    text,
)

logger = logging.getLogger(__name__)

KEY = "hubfile"

FIELDS = {
    "filename": text(boost=2, suggest=True, parts=True),
    "artifact_type": keyword(),
    "doi": keyword(),
    "pid": keyword(),
    "dataset_id": integer(),
    "lineage_id": integer(),
    "size_bytes": integer(),
    "published_at": date(),
}


def _dataset_search():
    from splent_io.splent_feature_dataset import search_sources

    return search_sources


def items():
    """Every file of the version each public lineage shows."""
    for shown in _dataset_search().items():
        yield from shown.files()


def document(hubfile) -> dict | None:
    """The document of a file of the version its lineage shows, or None for
    any other."""
    from splent_io.splent_feature_hubfile import artifacts

    datasets = _dataset_search()
    dataset = hubfile.dataset
    shown = datasets.shown_version(dataset) if dataset is not None else None
    if shown is None or shown.id != dataset.id:
        return None
    kind_name = artifacts.type_of(hubfile)
    kind = artifacts.get_type(kind_name)
    label = kind.label if kind else "file"
    return {
        "id": f"hubfile-{hubfile.id}",
        "type": "hubfile",
        "hubfile_id": hubfile.id,
        "filename": hubfile.name,
        "content": hubfile.name,
        "artifact_type": kind_name,
        "type_label": label[:1].upper() + label[1:],
        "dataset_id": dataset.id,
        "lineage_id": dataset.version_root().id,
        **datasets.identity_of(dataset),
        "dataset_title": dataset.ds_meta_data.title,
        "checksum": hubfile.checksum,
        "url": hubfile.get_url(),
        "landing_path": datasets.landing_of(dataset),
        "published_at": datasets._iso(datasets.published_at(dataset)),
        "size_in_bytes": hubfile.size,
        "size_bytes": hubfile.size,
        "size_in_human_format": hubfile.get_formatted_size(),
    }


def present(found: dict) -> dict:
    """What a page and /api/v1/search show of a file found: the landing of
    its dataset at the site's own address when it has a DOI."""
    from splent_framework.urls import site_root

    landing = found.get("landing_path")
    found["dataset_doi"] = (
        f"{site_root()}{landing}" if landing and found.get("doi") else None
    )
    found.setdefault("identifier_label", "DOI" if found.get("doi") else "ID")
    # The id a client of schema_version 1 reads: the file's.
    found["id"] = found.get("hubfile_id", found.get("id"))
    return found


def register(app) -> None:
    register_search_source(
        KEY,
        _l("Files"),
        fetch=None,
        resolve=lambda doc_id, user: None,
        items=items,
        document=document,
        fields=FIELDS,
        public=True,
        present=present,
        card="hubfile/_search_card.html",
        order=20,
    )
    register_search_facet(
        "artifact_type",
        _l("Kind of file"),
        field="artifact_type",
        kind=TERMS,
        sources=(KEY,),
        group=_l("Files"),
        order=210,
        labels=_kind_label,
    )


def _kind_label(name: str) -> str:
    """What the pages call a kind of file ("UVL model"), from the registry
    of types, which other features fill after this one starts."""
    from splent_io.splent_feature_hubfile import artifacts

    kind = artifacts.get_type(name)
    label = kind.label if kind else name
    return label[:1].upper() + label[1:]


# ── Keeping the index in step ───────────────────────────────────────────


def _search():
    from splent_framework.services.service_locator import get_service_class

    try:
        return get_service_class(current_app._get_current_object(), "SearchService")()
    except (KeyError, RuntimeError):
        return None


def index_files_of(dataset) -> None:
    """The files of ``dataset``'s lineage go to the search again: those of
    any version leave it, those of the version it shows now come in."""
    search = _search()
    if search is None or not hasattr(search, "remove_matching"):
        return
    try:
        search.remove_matching(KEY, "lineage_id", dataset.version_root().id)
        shown = _dataset_search().shown_version(dataset)
        if shown is not None:
            for hubfile in shown.files():
                search.index_item(KEY, hubfile)
    except Exception as error:  # noqa: BLE001 - the change itself stands
        logger.warning("Search not updated for the files of %s: %s", dataset.id, error)


def forget_files_of(dataset_id) -> None:
    search = _search()
    if search is None or not hasattr(search, "remove_matching"):
        return
    try:
        search.remove_matching(KEY, "dataset_id", dataset_id)
    except Exception as error:  # noqa: BLE001
        logger.warning("Search not updated for the files of %s: %s", dataset_id, error)
