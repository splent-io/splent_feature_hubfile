"""Functional tests for splent_feature_hubfile: the file routes, who may read
a file, the upload staging endpoints and the workbench on the dataset page,
including the room it leaves for the domain features."""

import html
import io
import json
import os
import re
from unittest.mock import patch

import pytest
from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)


CSV = "station,date,mm\nSVQ,2026-10-01,3.2\n"


def _public_file(test_client, make_user, make_dataset, make_hubfile, **kwargs):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, **kwargs)
        hubfile = make_hubfile(
            dataset, name="model.uvl", content="features\n    Pizza\n"
        )
        make_hubfile(dataset, name="other.uvl")
        return dataset.id, hubfile.id


def _published_on_the_hub(test_client, make_user, make_dataset, make_hubfile):
    """A dataset published under an identifier of the hub's own, no DOI, as
    local_publication publishes one (its public id), with a CSV: its public
    id and the file's id."""
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DatasetStatus

    with test_client.application.app_context():
        dataset = make_dataset(make_user(), doi=None)
        hubfile = make_hubfile(dataset, name="readings.csv", content=CSV)
        dataset.pid, dataset.pid_scheme = dataset.public_id, "local"
        dataset.status = DatasetStatus.PUBLISHED.value
        db.session.commit()
        return dataset.public_id, hubfile.id


def _public_id(test_client, dataset_id):
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        return db.session.get(DataSet, dataset_id).public_id


def _panel_nouns(test_client):
    """What the workbench calls the files of this product's hub."""
    from splent_io.splent_feature_hubfile.hooks import workbench_panel

    with test_client.application.app_context():
        return workbench_panel()["nouns"]


def _panel_key(test_client):
    """The key of the file's panel in this product: its one file type's."""
    from splent_io.splent_feature_hubfile.hooks import workbench_panel

    with test_client.application.app_context():
        return workbench_panel()["key"]


@pytest.fixture
def isolated_hooks(monkeypatch):
    """Register hooks for one test only."""
    monkeypatch.setattr(
        template_hooks, "_hooks", {k: list(v) for k, v in template_hooks._hooks.items()}
    )


@pytest.fixture
def takes_any_file(isolated_artifacts, monkeypatch, test_app):
    """A hub whose one file type is hubfile's own, which takes any file,
    whatever types the features of the product register."""
    artifacts = isolated_artifacts
    for name in [name for name in artifacts._types if name != artifacts.GENERIC]:
        del artifacts._types[name]
    monkeypatch.setitem(test_app.config, "HUBFILE_FILE_EXTENSIONS", ["*"])
    return artifacts


def _state(body):
    """What the workbench's script reads of the page (hooks.workbench_state)."""
    data = re.search(
        r'<script type="application/json" id="workbench-data"[^>]*>(.*?)</script>',
        body,
        re.S,
    )
    assert data, "the page has no workbench data"
    return json.loads(html.unescape(data.group(1)))


# ── The workbench on the dataset page ────────────────────────────────────────


def test_dataset_page_shows_the_workbench(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    assert "No models in this dataset yet" not in body
    assert 'id="workbench-editor"' in body
    assert 'id="file-tree"' in body
    # The files always in view, each a link to its page, the open one the
    # current page; and a list to pick one from on a narrow screen.
    assert re.search(
        r'<a class="workbench-tree-item workbench-tree-link" href="/doi/10\.1234/test1/files/model\.uvl"'
        r'[^>]*aria-current="page"',
        body,
    )
    assert 'href="/doi/10.1234/test1/files/other.uvl"' in body
    assert re.search(r'<option value="\d+" selected>model\.uvl</option>', body)
    # What the hub calls its files: models in a hub of UVL models, files in
    # an app without the feature that names them.
    assert f"2 {_panel_nouns(test_client)}" in body
    # CodeMirror ships in the feature's workbench bundle (SD-01): the page
    # asks no other site, and serves no vendored copy.
    assert "/hubfile/dist/workbench.bundle.js" in body
    assert "/hubfile/dist/workbench.css" in body
    assert "/hubfile/vendor/" not in body
    assert "cdn.jsdelivr.net/npm/codemirror" not in body
    # Its data is no script, and the workbench's script is the bundle's
    # (no inline script runs on the page for it).
    assert '<script type="application/json" id="workbench-data"' in body
    assert "const WORKBENCH" not in body
    # Without another view (factlabel adds one) the code is the only view,
    # with no tabs to choose between.
    if not get_template_hooks("hubfile.workbench.views"):
        assert 'role="tablist"' not in body
        assert 'id="workbench-view-code"' in body


def test_a_file_url_opens_that_file(test_client, make_user, make_dataset, make_hubfile):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    response = test_client.get("/doi/10.1234/test1/files/model.uvl")

    assert response.status_code == 200
    body = response.data.decode()
    assert _state(body)["initialFileId"] == file_id
    assert re.search(
        r'href="/doi/10\.1234/test1/files/model\.uvl"[^>]*aria-current="page"', body
    )
    # dataset's breadcrumb names the file the route chose, whatever classes
    # it draws the entry with.
    assert re.search(r'<li class="breadcrumb-item[^"]*"[^>]*>model\.uvl</li>', body)
    assert "file_view_cookie=" in response.headers["Set-Cookie"]


def test_the_landing_opens_the_file_it_is_asked_for(
    test_client, make_user, make_dataset, make_hubfile
):
    """?file=<id> opens that file of the dataset; another dataset's file, or
    none, leaves the first open."""
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile
    )
    with test_client.application.app_context():
        from splent_io.splent_feature_dataset.models import DataSet
        from splent_framework.db import db

        other_id = next(
            f.id for f in db.session.get(DataSet, dataset_id).files() if f.id != file_id
        )

    asked = _state(
        test_client.get(f"/doi/10.1234/test1/?file={other_id}").data.decode()
    )
    stray = _state(test_client.get("/doi/10.1234/test1/?file=999999").data.decode())

    assert asked["initialFileId"] == other_id
    assert stray["initialFileId"] == file_id


def test_an_unknown_file_or_doi_is_404(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    assert test_client.get("/doi/10.1234/test1/files/nope.uvl").status_code == 404
    assert test_client.get("/doi/10.9/none/files/model.uvl").status_code == 404


def test_domain_features_extend_the_workbench(
    test_client, make_user, make_dataset, make_hubfile, isolated_hooks
):
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile
    )
    register_template_hook(
        "hubfile.workbench.export_items",
        lambda f: '<li><a class="dropdown-item" href="#" data-export="splot">SPLOT</a></li>',
    )
    register_template_hook(
        "hubfile.workbench.file_urls", lambda f: {"splot": f"/splot/{f.id}"}
    )
    register_template_hook(
        "hubfile.workbench.actions",
        lambda f: f'<a id="ide" data-workbench-href="ide_url" href="/ide/{f.id}">IDE</a>',
    )
    # The name flamapy 0.3 filled, still drawn for one minor.
    register_template_hook(
        "hubfile.workbench.uvl_actions", lambda f: '<a id="legacy">IDE</a>'
    )
    register_template_hook(
        "hubfile.workbench.dialogs", lambda f: '<div class="modal" id="extra-dialog">'
    )
    register_template_hook(
        "hubfile.workbench.scripts", lambda d: f"<script>/* mode {d.id} */</script>"
    )
    register_template_hook(
        "hubfile.workbench.file_view",
        lambda f: {"mode": "pizza", "label": "PIZZA", "logo": "/pizza.svg"},
    )
    register_template_hook(
        "hubfile.workbench.views",
        lambda f: {
            "key": "extra",
            "label": "Extra",
            "panel": '<div id="extra-view">view</div>',
            "actions": '<button id="extra-action">Go</button>',
        },
    )
    # The name factlabel 0.7 filled, still drawn for one minor.
    register_template_hook(
        "hubfile.workbench.side_panel",
        lambda f: '<div class="card" data-panel-key="side">side</div>',
    )
    register_template_hook(
        "hubfile.workbench.content", lambda f: {"ide_url": f"/ide/{f.id}"}
    )

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    content = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()

    assert 'data-export="splot"' in body
    assert f'"splot": "/splot/{file_id}"' in body
    assert f'href="/ide/{file_id}"' in body
    assert 'id="legacy"' in body
    # Another view is a tab beside the code, its panel hidden until it is
    # chosen, with the buttons it has while it is open.
    key = _panel_key(test_client)
    assert re.search(r'role="tab" id="workbench-tab-code"\s+aria-selected="true"', body)
    assert re.search(r'role="tab" id="workbench-tab-extra"[^>]*>Extra</button>', body)
    assert re.search(
        r'role="tabpanel" id="workbench-view-extra"[^>]*data-panel-key="extra"[^>]*hidden>'
        r'<div id="extra-view">',
        body,
    )
    assert f'id="workbench-view-code" data-panel-key="{key}"' in body
    assert re.search(
        r'data-workbench-view-actions="extra" hidden><button id="extra-action">', body
    )
    assert 'data-panel-key="side"' in body
    assert 'id="extra-dialog"' in body
    # Its script comes after CodeMirror, whose bundle comes after the data.
    script = body.index(f"/* mode {dataset_id} */")
    assert (
        body.index('id="workbench-data"') < body.index("workbench.bundle.js") < script
    )
    # The open file is shown as its feature says, and so is each one.
    assert re.search(r'id="workbench-file-logo" src="/pizza.svg"', body)
    assert all(f["view"]["mode"] == "pizza" for f in _state(body)["files"])
    assert re.search(r'id="workbench-export-file">PIZZA<', body)
    assert content["ide_url"] == f"/ide/{file_id}"


def test_a_hub_of_any_file_browses_files(
    test_client, make_user, make_dataset, make_hubfile, takes_any_file
):
    """A hub whose one type is the generic one calls its files files, keys
    the file's panel "file" and remembers it under hubfile's own keys."""
    public_id, _ = _published_on_the_hub(
        test_client, make_user, make_dataset, make_hubfile
    )

    body = test_client.get(f"/records/{public_id}/files/readings.csv").data.decode()

    for words in ("Files</h2>", "Go to file", "Open a file", "No files match."):
        assert words in body
    assert "Go to model" not in body and "Models</h2>" not in body
    assert 'id="workbench-view-code" data-panel-key="file"' in body
    assert _state(body)["panelStorage"] == "hubfile.workbench"


def test_the_feature_that_knows_the_type_names_its_files(
    test_client, make_user, make_dataset, make_hubfile, takes_models, isolated_hooks
):
    """hubfile.workbench.panel: what a hub whose one type is the "model"
    one calls its files, and where it keeps its panels' state."""
    register_template_hook(
        "hubfile.workbench.panel",
        lambda kind: {"noun": "model", "nouns": "models", "storage": "models.wb"}
        if kind is not None and kind.name == "model"
        else {},
    )
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    assert "Models</h2>" in body and "Go to model" in body
    # The code view is keyed by the type.
    assert 'data-panel-key="model"' in body
    assert _state(body)["panelStorage"] == "models.wb"


# ── Reading a file ───────────────────────────────────────────────────────────


def test_workbench_content(test_client, make_user, make_dataset, make_hubfile):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    data = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()

    assert data["name"] == "model.uvl"
    assert data["content"] == "features\n    Pizza\n"
    assert data["download_url"] == f"/hubfiles/download/{file_id}"
    assert data["raw_url"] == f"/hubfiles/raw/{file_id}/model.uvl"
    assert data["view_url"] == "/doi/10.1234/test1/files/model.uvl"
    assert data["repaired_notice"] is None


def test_a_repaired_copy_is_shown_saying_so_and_the_download_stays_published(
    test_client, make_user, make_dataset, make_hubfile, tmp_path
):
    """A model repaired after it was published shows its readable copy in
    the workbench, with a notice; its download is what was published."""
    from splent_framework.db import db

    from splent_io.splent_feature_hubfile.models import Hubfile
    from splent_io.splent_feature_hubfile.storage import StorageService

    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)
    repaired = tmp_path / "repaired.uvl"
    repaired.write_text('features\n    "Pizza"\n')
    with test_client.application.app_context():
        StorageService().put_readable(db.session.get(Hubfile, file_id), str(repaired))

    data = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()
    download = test_client.get(f"/hubfiles/download/{file_id}")

    assert data["content"] == 'features\n    "Pizza"\n'
    assert "repaired after it was published" in data["repaired_notice"]
    assert download.get_data(as_text=True) == "features\n    Pizza\n"
    plain = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()
    assert plain["repaired_notice"]


def test_download_raw_and_raw_by_doi(
    test_client, make_user, make_dataset, make_hubfile
):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    download = test_client.get(f"/hubfiles/download/{file_id}")
    raw = test_client.get(
        f"/hubfiles/raw/{file_id}/model.uvl",
        headers={"Origin": "https://ide.flamapy.org"},
    )
    by_doi = test_client.get("/doi/10.1234/test1/files/raw/model.uvl/")

    assert download.data == b"features\n    Pizza\n"
    assert "attachment" in download.headers["Content-Disposition"]
    assert "file_download_cookie=" in download.headers["Set-Cookie"]
    # A UVL model is text, which flamapyIDE and FactLabel fetch from their
    # sites, with no credentials.
    assert raw.content_type == "text/plain; charset=utf-8"
    assert raw.headers["Access-Control-Allow-Origin"] == "*"
    assert "Access-Control-Allow-Credentials" not in raw.headers
    assert by_doi.data == raw.data
    assert by_doi.content_type == "text/plain; charset=utf-8"


# ── What a raw address answers ───────────────────────────────────────────────

ANOTHER_SITE = "https://fmfactlabel.github.io"


def _raw_addresses(test_client, dataset_id, file_id, name):
    """The three raw addresses of a file: by its id, under the DOI landing
    (with its slash: the router sends the form without it there) and under
    the canonical one."""
    public_id = _public_id(test_client, dataset_id)
    return (
        f"/hubfiles/raw/{file_id}/{name}",
        f"/doi/10.1234/test1/files/raw/{name}/",
        f"/records/{public_id}/files/raw/{name}",
    )


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("paper.pdf", "application/pdf"),
        ("photo.PNG", "image/png"),
        ("photo.jpg", "image/jpeg"),
        ("photo.jpeg", "image/jpeg"),
        ("animation.gif", "image/gif"),
        ("photo.webp", "image/webp"),
        ("page.html", "text/plain; charset=utf-8"),
        ("drawing.svg", "text/plain; charset=utf-8"),
        ("readings.csv", "text/plain; charset=utf-8"),
        ("no_extension", "text/plain; charset=utf-8"),
    ],
)
def test_a_raw_address_answers_a_safe_type_as_itself_and_any_other_as_text(
    test_client,
    make_user,
    make_dataset,
    make_hubfile,
    takes_any_file,
    name,
    content_type,
):
    """Nothing a file holds runs on the hub's origin: PDF and the images a
    browser shows as they are, anything else as text, never as HTML or
    SVG; no type guessed, and what the browser opens sandboxed."""
    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        hubfile = make_hubfile(dataset, name=name, content="<svg onload=alert(1)>")
        dataset_id, file_id = dataset.id, hubfile.id

    for address in _raw_addresses(test_client, dataset_id, file_id, name):
        response = test_client.get(address)

        assert response.status_code == 200, address
        assert response.content_type == content_type, address
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Content-Security-Policy"] == "sandbox"


def test_a_public_file_is_open_to_every_site_without_credentials(
    test_client, make_user, make_dataset, make_hubfile
):
    """D7: CORS * at each raw address of a public file of a published
    dataset, as version 2.12 answered /hubfiles/raw/ alone."""
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile
    )

    for address in _raw_addresses(test_client, dataset_id, file_id, "model.uvl"):
        response = test_client.get(address, headers={"Origin": ANOTHER_SITE})

        assert response.status_code == 200, address
        assert response.headers["Access-Control-Allow-Origin"] == "*"
        assert "Access-Control-Allow-Credentials" not in response.headers


def test_a_drafts_file_is_open_to_no_other_site(
    test_client, make_user, make_dataset, make_hubfile, login
):
    """Its owner reads it, on the hub; another site gets no CORS for it,
    nor for a file that is not there."""
    _, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile, doi=None
    )
    login()

    draft = test_client.get(
        f"/hubfiles/raw/{file_id}/model.uvl", headers={"Origin": ANOTHER_SITE}
    )
    missing = test_client.get("/hubfiles/raw/999/model.uvl")

    assert draft.status_code == 200
    assert "Access-Control-Allow-Origin" not in draft.headers
    assert draft.headers["Content-Security-Policy"] == "sandbox"
    assert missing.status_code == 404
    assert "Access-Control-Allow-Origin" not in missing.headers


def test_another_site_follows_a_public_file_to_its_new_name(
    test_client, make_user, make_dataset, make_hubfile
):
    _, _, file_id = _renamed_file(test_client, make_user, make_dataset, make_hubfile)

    old = test_client.get(
        f"/hubfiles/raw/{file_id}/model.uvl", headers={"Origin": ANOTHER_SITE}
    )

    assert old.status_code == 308
    assert old.headers["Access-Control-Allow-Origin"] == "*"


def test_a_raw_address_answers_the_preflight_of_any_site(test_client):
    response = test_client.open(
        "/doi/10.1234/test1/files/raw/model.uvl/",
        method="OPTIONS",
        headers={
            "Origin": ANOTHER_SITE,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Accept",
        },
    )

    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "GET" in response.headers["Access-Control-Allow-Methods"]
    assert response.headers["Access-Control-Allow-Headers"] == "Accept"
    assert "Access-Control-Allow-Credentials" not in response.headers


# ── A file of a dataset without a DOI ────────────────────────────────────────


def test_a_file_published_on_the_hub_is_public_under_its_landing(
    test_client, make_user, make_dataset, make_hubfile
):
    """A dataset with an identifier of the hub's own has its landing at
    /records/<public_id>/, and its files their pages and raw addresses under
    it, open to anyone, as /doi/<doi>/files/ are for a DOI."""
    public_id, file_id = _published_on_the_hub(
        test_client, make_user, make_dataset, make_hubfile
    )

    page = test_client.get(f"/records/{public_id}/files/readings.csv")
    raw = test_client.get(f"/records/{public_id}/files/raw/readings.csv")
    content = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()

    assert page.status_code == 200
    body = page.data.decode()
    state = _state(body)
    assert state["initialFileId"] == file_id
    # The workbench takes a reader to its page there, never to the owner's
    # view of a draft, which a visitor cannot open.
    assert state["files"][0]["viewUrl"] == f"/records/{public_id}/files/readings.csv"
    assert f'href="/records/{public_id}/files/readings.csv"' in body
    assert "/datasets/unsynchronized/" not in body
    assert content["view_url"] == f"/records/{public_id}/files/readings.csv"
    assert raw.status_code == 200
    assert raw.data == CSV.encode()
    assert raw.content_type == "text/plain; charset=utf-8"
    assert test_client.get(f"/records/{public_id}/files/nope.csv").status_code == 404


def test_a_draft_has_no_file_pages_under_a_landing(
    test_client, make_user, make_dataset, make_hubfile, login
):
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile, doi=None
    )
    public_id = _public_id(test_client, dataset_id)

    assert test_client.get(f"/records/{public_id}/files/model.uvl").status_code == 404
    raw = f"/records/{public_id}/files/raw/model.uvl"
    assert test_client.get(raw).status_code == 404
    login()
    # Its owner reads it where a draft is read.
    body = test_client.get(
        f"/datasets/unsynchronized/{dataset_id}/files/{file_id}"
    ).data.decode()
    assert f"/datasets/unsynchronized/{dataset_id}/files/{file_id}" in [
        f["viewUrl"] for f in _state(body)["files"]
    ]


def test_a_withdrawn_dataset_leaves_no_file_under_its_landing(
    test_client, make_user, make_dataset, make_hubfile
):
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DataSet, DatasetStatus

    public_id, _ = _published_on_the_hub(
        test_client, make_user, make_dataset, make_hubfile
    )
    with test_client.application.app_context():
        dataset = DataSet.query.filter_by(public_id=public_id).one()
        dataset.status = DatasetStatus.WITHDRAWN.value
        db.session.commit()

    assert (
        test_client.get(f"/records/{public_id}/files/readings.csv").status_code == 410
    )
    raw = f"/records/{public_id}/files/raw/readings.csv"
    assert test_client.get(raw).status_code == 410


def test_a_file_with_a_doi_answers_under_the_canonical_landing_too(
    test_client, make_user, make_dataset, make_hubfile
):
    """/records/<public_id>/ is every published dataset's landing (CO-5):
    its files answer there as well, and the workbench keeps the /doi
    addresses version 2.12 froze."""
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile
    )
    public_id = _public_id(test_client, dataset_id)

    page = test_client.get(f"/records/{public_id}/files/model.uvl")
    raw = test_client.get(f"/records/{public_id}/files/raw/model.uvl")

    assert page.status_code == 200
    assert "/doi/10.1234/test1/files/model.uvl" in [
        f["viewUrl"] for f in _state(page.data.decode())["files"]
    ]
    assert raw.data == test_client.get("/doi/10.1234/test1/files/raw/model.uvl/").data


def test_the_endpoints_keep_their_names_of_0_9(test_client):
    """raw_file and view_file_by_doi answer the addresses raw_uvl and
    view_uvl_with_doi did, and the old names still build them for a minor
    (generator looks raw_uvl up)."""
    from flask import url_for

    app = test_client.application
    with app.test_request_context():
        raw = {"file_id": 7, "filename": "readings.csv"}
        page = {"doi": "10.1234/test1", "filename": "model.uvl"}
        assert url_for("hubfile.raw_uvl", **raw) == url_for("hubfile.raw_file", **raw)
        assert url_for("hubfile.view_uvl_with_doi", **page) == url_for(
            "hubfile.view_file_by_doi", **page
        )
    assert "hubfile.raw_uvl" in app.view_functions
    adapter = app.url_map.bind("localhost")
    assert adapter.match("/hubfiles/raw/7/readings.csv")[0] == "hubfile.raw_file"
    assert adapter.match("/doi/10.1/x/files/a.uvl")[0] == "hubfile.view_file_by_doi"


def test_raw_refuses_a_wrong_filename(
    test_client, make_user, make_dataset, make_hubfile
):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    assert test_client.get(f"/hubfiles/raw/{file_id}/other-name.uvl").status_code == 400


def _renamed_file(test_client, make_user, make_dataset, make_hubfile, **kwargs):
    """A file served as sub/model.uvl until it was renamed to
    model~2.uvl, as the migration from version 2.12 renames a second file on
    one path (DM-10), next to the file that kept that path."""
    from splent_framework.db import db

    from splent_io.splent_feature_hubfile.models import HubfileAlias

    with test_client.application.app_context():
        dataset = make_dataset(make_user(), **kwargs)
        kept = make_hubfile(dataset, name="model.uvl", directory="sub")
        renamed = make_hubfile(
            dataset, name="model~2.uvl", directory="sub", content="features\n    B\n"
        )
        db.session.add(
            HubfileAlias(hubfile_id=renamed.id, directory_path="sub", name="model.uvl")
        )
        db.session.commit()
        return dataset.id, kept.id, renamed.id


def test_a_name_a_file_had_leads_to_the_one_it_has(
    test_client, make_user, make_dataset, make_hubfile
):
    """DM-10: /hubfiles/raw/<id>/<old name> answers a 308 to the current
    name, where it answered 400; any other name is still refused."""
    _, _, file_id = _renamed_file(test_client, make_user, make_dataset, make_hubfile)

    old = test_client.get(f"/hubfiles/raw/{file_id}/model.uvl")

    assert old.status_code == 308
    assert old.headers["Location"].endswith(f"/hubfiles/raw/{file_id}/model~2.uvl")
    assert test_client.get(old.headers["Location"]).data == b"features\n    B\n"
    # Compared exactly, as the name is.
    assert test_client.get(f"/hubfiles/raw/{file_id}/Model.uvl").status_code == 400
    assert test_client.get(f"/hubfiles/raw/{file_id}/other.uvl").status_code == 400


def test_a_path_a_file_had_under_the_doi_leads_to_the_one_it_has(
    test_client, make_user, make_dataset, make_hubfile
):
    """A path a file of the dataset has now is that file's; only a path no
    file has any more follows an alias."""
    with test_client.application.app_context():
        from splent_framework.db import db

        from splent_io.splent_feature_hubfile.models import HubfileAlias

        dataset = make_dataset(make_user())
        hubfile = make_hubfile(dataset, name="new.uvl", directory="sub")
        db.session.add(
            HubfileAlias(hubfile_id=hubfile.id, directory_path="old", name="was.uvl")
        )
        db.session.commit()

    # With its slash: the route answers the one without it by sending it there.
    raw = test_client.get("/doi/10.1234/test1/files/raw/old/was.uvl/")
    view = test_client.get("/doi/10.1234/test1/files/was.uvl")

    assert raw.status_code == 308
    assert raw.headers["Location"].endswith("/doi/10.1234/test1/files/raw/sub/new.uvl/")
    assert view.status_code == 308
    assert view.headers["Location"].endswith("/doi/10.1234/test1/files/new.uvl")
    assert (
        test_client.get("/doi/10.1234/test1/files/raw/old/other.uvl/").status_code
        == 404
    )


def test_the_path_two_files_had_stays_the_first_ones(
    test_client, make_user, make_dataset, make_hubfile
):
    """DM-10: version 2.12 served the first of two files on one path at it,
    and so does 3.0; the second, renamed, keeps its old raw address by id."""
    _, kept_id, renamed_id = _renamed_file(
        test_client, make_user, make_dataset, make_hubfile
    )

    by_doi = test_client.get("/doi/10.1234/test1/files/raw/sub/model.uvl/")

    assert by_doi.status_code == 200
    assert by_doi.data == b"features\n    Root\n"
    assert test_client.get(f"/hubfiles/raw/{kept_id}/model.uvl").status_code == 200
    assert test_client.get(f"/hubfiles/raw/{renamed_id}/model.uvl").status_code == 308


def test_an_alias_leads_nowhere_a_reader_may_not_go(
    test_client, make_user, make_dataset, make_hubfile
):
    """The file is checked first: a draft's old name is a 404 to a visitor,
    as its new one."""
    _, _, file_id = _renamed_file(
        test_client, make_user, make_dataset, make_hubfile, doi=None
    )

    assert test_client.get(f"/hubfiles/raw/{file_id}/model.uvl").status_code == 404


def test_an_alias_goes_with_its_file(
    test_client, make_user, make_dataset, make_hubfile
):
    from splent_framework.db import db

    from splent_io.splent_feature_hubfile.models import Hubfile, HubfileAlias
    from splent_io.splent_feature_hubfile.services import HubfileService

    _, _, file_id = _renamed_file(test_client, make_user, make_dataset, make_hubfile)
    with test_client.application.app_context():
        HubfileService().remove(db.session.get(Hubfile, file_id))
        db.session.commit()

        assert HubfileAlias.query.count() == 0


def test_files_of_a_local_dataset_are_for_its_owner_only(
    test_client, make_user, make_dataset, make_hubfile, login
):
    """Anyone else is told the file is not there (404), the visitor and the
    signed-in stranger alike: dataset's access policy (DS-2)."""
    dataset_id, file_id = _public_file(
        test_client, make_user, make_dataset, make_hubfile, doi=None
    )
    with test_client.application.app_context():
        make_user("other@example.com")
    urls = [
        f"/hubfiles/{file_id}/workbench-content",
        f"/hubfiles/download/{file_id}",
        f"/hubfiles/raw/{file_id}/model.uvl",
    ]

    assert [test_client.get(u).status_code for u in urls] == [404] * 3
    login("other@example.com")
    assert [test_client.get(u).status_code for u in urls] == [404] * 3
    assert (
        test_client.get(
            f"/datasets/unsynchronized/{dataset_id}/files/{file_id}"
        ).status_code
        == 404
    )
    test_client.get("/logout")
    login()
    assert [test_client.get(u).status_code for u in urls] == [200] * 3
    assert (
        test_client.get(
            f"/datasets/unsynchronized/{dataset_id}/files/{file_id}"
        ).status_code
        == 200
    )


def test_a_file_of_another_dataset_is_not_opened_in_this_one(
    test_client, make_user, make_dataset, make_hubfile, login
):
    with test_client.application.app_context():
        user = make_user()
        mine = make_dataset(user, doi=None)
        other = make_dataset(user, doi=None, title="Other")
        foreign_file = make_hubfile(other)
        mine_id, foreign_id = mine.id, foreign_file.id
    login()

    assert (
        test_client.get(
            f"/datasets/unsynchronized/{mine_id}/files/{foreign_id}"
        ).status_code
        == 404
    )


# ── The workbench's own assets and icons ─────────────────────────────────────


def test_a_file_no_feature_knows_is_plain_text_under_its_label(
    test_client, make_user, make_dataset, make_hubfile, isolated_hooks
):
    """The hub knows no format: without a feature that shows the file, the
    panel names the file's type and draws no logo, and the editor no mode."""
    template_hooks._hooks["hubfile.workbench.file_view"] = []
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    logo = re.search(r'<img id="workbench-file-logo"[^>]*>', body).group(0)
    label = re.search(r'<span id="workbench-file-label"[^>]*>([^<]*)<', body)

    assert "src=" not in logo and "d-none" in logo
    assert label.group(1).strip() and "d-none" not in label.group(0)
    assert all(f["view"]["mode"] is None for f in _state(body)["files"])
    assert "uvl_logo" not in body


def test_the_workbench_buttons_are_icons_with_names(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    buttons = re.findall(
        r"<button\b[^>]*hubfile-icon-btn[^>]*>.*?</button>", body, re.S
    )

    # Copy, and those the views add (factlabel's); Download says it in words.
    assert any('id="workbench-copy"' in button for button in buttons)
    assert re.search(
        r'id="workbench-export-toggle"[^>]*>\s*<svg[^>]*>.*?</svg>Download', body, re.S
    )
    for button in buttons:
        assert "aria-label=" in button.split(">", 1)[0], button
        assert 'class="splent-icon' in button


# ── Upload staging ───────────────────────────────────────────────────────────


@pytest.fixture
def imports_from_github(test_app):
    """The import from GitHub, which a product may leave out
    (HUBFILE_GITHUB_IMPORT = false)."""
    from splent_io.splent_feature_hubfile.routes import imports_from_github

    if not imports_from_github(test_app.config):
        pytest.skip("the product imports nothing from GitHub")


@pytest.mark.parametrize(
    ("extensions", "suggested"),
    [(["*"], "data/readings.csv or data/"), ([".pdf"], "data/file.pdf or data/")],
)
def test_the_github_import_suggests_a_file_the_hub_takes(
    test_client,
    make_user,
    login,
    storage,
    takes_any_file,
    monkeypatch,
    imports_from_github,
    extensions,
    suggested,
):
    monkeypatch.setitem(
        test_client.application.config, "HUBFILE_FILE_EXTENSIONS", extensions
    )
    with test_client.application.app_context():
        make_user()
    login()

    body = test_client.get("/datasets/upload").data.decode()

    assert f'id="github_path" class="form-control" placeholder="{suggested}"' in body


def test_the_upload_form_loads_the_dropzone_through_datasets_slot(
    test_client, make_user, login, storage
):
    # dataset's form names no hubfile script. This feature puts its bundle
    # in the dataset.form.scripts slot, which comes ahead of dataset's own.
    from splent_io.splent_feature_hubfile.hooks import form_scripts

    with test_client.application.app_context():
        make_user()
    login()

    body = test_client.get("/datasets/upload").data.decode()

    assert form_scripts in get_template_hooks("dataset.form.scripts")
    assert '<script src="/hubfile/dist/hubfile.bundle.js' in body
    assert body.index("/hubfile/dist/hubfile.bundle.js") < body.index(
        "/dataset/dist/dataset.bundle.js"
    )


def test_upload_requires_login_a_file_and_a_uuid(
    test_client, make_user, login, storage
):
    assert test_client.post("/hubfile/upload").status_code == 302
    with test_client.application.app_context():
        make_user()
    login()

    assert test_client.post("/hubfile/upload", data={"uuid": "u"}).status_code == 400
    no_uuid = test_client.post(
        "/hubfile/upload", data={"file": (io.BytesIO(b"features"), "m.uvl")}
    )
    assert no_uuid.status_code == 400


def test_upload_delete_and_clear_an_upload(
    test_client, make_user, login, store, takes_models
):
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    with test_client.application.app_context():
        make_user()
    login()
    upload_id = new_upload_id()

    uploaded = test_client.post(
        "/hubfile/upload",
        data={
            "upload_id": upload_id,
            "uuid": "abc",
            "file": (io.BytesIO(b"features\n    Root"), "m.uvl"),
        },
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 200
    body = uploaded.get_json()
    assert (body["upload_id"], body["part"]) == (upload_id, "abc")
    assert body["files"] == [
        {"name": "m.uvl", "relative_path": "m.uvl", "size": 17, "type": "model"}
    ]
    assert len(os.listdir(store / "uploads" / upload_id)) == 1

    assert test_client.post("/hubfile/delete", json={}).status_code == 400
    assert (
        test_client.post(
            "/hubfile/delete", json={"upload_id": upload_id, "part": "nope"}
        ).status_code
        == 404
    )
    assert (
        test_client.post(
            "/hubfile/delete", json={"upload_id": upload_id, "part": "abc"}
        ).status_code
        == 200
    )
    assert os.listdir(store / "uploads" / upload_id) == []

    test_client.post(
        "/hubfile/upload",
        data={
            "upload_id": upload_id,
            "uuid": "def",
            "file": (io.BytesIO(b"features\n    Root"), "n.uvl"),
        },
        content_type="multipart/form-data",
    )
    cleared = test_client.post("/hubfile/clear_temp", json={"upload_id": upload_id})
    assert cleared.status_code == 200
    assert not (store / "uploads" / upload_id).exists()


def test_a_file_the_hub_does_not_take_comes_back_as_an_error_for_the_zone(
    test_client, make_user, login, storage, takes_models
):
    """The zone shows the server's message on the file: a JSON message,
    never a page."""
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    takes_models.register_ingest_validator(
        "model", lambda path, name: [f"{name}: Line 1:0 - no root feature"]
    )
    with test_client.application.app_context():
        make_user()
    login()

    def upload(name, data):
        return test_client.post(
            "/hubfile/upload",
            data={
                "upload_id": new_upload_id(),
                "uuid": "p",
                "file": (io.BytesIO(data), name),
            },
            content_type="multipart/form-data",
            headers={"Accept": "application/json"},
        )

    invalid = upload("bad.uvl", b"nonsense")
    other = upload("paper.pdf", b"%PDF")
    big = upload("big.uvl", b"x" * 4096)

    assert invalid.status_code == 400
    assert invalid.get_json() == {"message": "bad.uvl: Line 1:0 - no root feature"}
    assert other.status_code == 400
    assert "paper.pdf is not a file this hub takes" in other.get_json()["message"]
    assert big.status_code == 413
    assert "1 KB a test model may have" in big.get_json()["message"]


def test_a_request_bigger_than_any_upload_is_a_413_for_the_zone(
    test_client, make_user, login, storage, takes_models, monkeypatch
):
    """The cap of the upload is the largest file it takes (a 64 KB ZIP
    here) and the form around it, and a body announced bigger is answered
    with JSON before anything reads it: CSRF's check included."""
    monkeypatch.delenv("MAX_CONTENT_LENGTH", raising=False)
    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.post(
        "/hubfile/upload",
        data={"uuid": "p", "file": (io.BytesIO(b"x" * (2 * 1024 * 1024)), "huge.zip")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 413
    assert response.get_json()["code"] == "file_too_large"
    assert response.get_json()["message"] == (
        "The file is larger than the 64 KB an upload takes."
    )
    # Every other route keeps the app's cap.
    from splent_io.splent_feature_hubfile.routes import upload_request_limit

    with test_client.application.test_request_context():
        assert upload_request_limit() == 64 * 1024 + 1024 * 1024


def test_a_zip_is_staged_file_by_file(
    test_client, make_user, login, store, takes_models
):
    import zipfile as zf

    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    with test_client.application.app_context():
        make_user()
    login()
    buffer = io.BytesIO()
    with zf.ZipFile(buffer, "w") as archive:
        archive.writestr("wrap/a.uvl", "features\n    A")
        archive.writestr("wrap/sub/b.uvl", "features\n    B")
    buffer.seek(0)

    response = test_client.post(
        "/hubfile/upload",
        data={"upload_id": new_upload_id(), "uuid": "z", "file": (buffer, "m.zip")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert [f["relative_path"] for f in response.get_json()["files"]] == [
        "a.uvl",
        "sub/b.uvl",
    ]


def _github_body(content=b"features\n    Root", payload=None):
    """What the safe fetch answers: the bytes of the file, or the API's JSON."""
    from splent_framework.fetch import Fetched

    if payload is not None:
        content = json.dumps(payload).encode()
    return Fetched(content, "application/octet-stream", "")


FETCH = "splent_io.splent_feature_hubfile.routes.fetch"


def test_upload_from_github_stages_the_raw_file(
    test_client, make_user, login, store, takes_models, imports_from_github
):
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    with test_client.application.app_context():
        make_user()
    login()
    upload_id = new_upload_id()

    with patch(FETCH, return_value=_github_body()) as fetch:
        response = test_client.post(
            "/hubfile/upload-github",
            json={
                "upload_id": upload_id,
                "uuid": "gh1",
                "github_url": "https://github.com/o/r.git",
                "branch": "dev",
                "file_path": "m/a.uvl",
            },
        )

    assert response.status_code == 200
    # Through the safe fetch: GitHub's hosts only, within the type's size.
    assert fetch.call_args.args == (
        "https://raw.githubusercontent.com/o/r/dev/m/a.uvl",
    )
    assert set(fetch.call_args.kwargs["allowed_hosts"]) == {
        "raw.githubusercontent.com",
        "api.github.com",
    }
    assert fetch.call_args.kwargs["max_bytes"] > 0
    body = response.get_json()
    assert (body["part"], body["files"][0]["name"]) == ("gh1", "a.uvl")
    assert len(os.listdir(store / "uploads" / upload_id)) == 1


def test_a_repository_named_after_a_github_page_keeps_its_name(
    test_client, make_user, login, store, takes_models, imports_from_github
):
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    with test_client.application.app_context():
        make_user()
    login()

    with patch(FETCH, return_value=_github_body()) as fetch:
        test_client.post(
            "/hubfile/upload-github",
            json={
                "upload_id": new_upload_id(),
                "uuid": "gh1",
                "github_url": "https://github.com/o/o.github.io.git",
                "branch": "dev",
                "file_path": "m/a.uvl",
            },
        )

    assert fetch.call_args.args == (
        "https://raw.githubusercontent.com/o/o.github.io/dev/m/a.uvl",
    )


def test_upload_from_github_validates_its_input(
    test_client, make_user, login, takes_models, imports_from_github
):
    with test_client.application.app_context():
        make_user()
    login()

    def post(payload):
        return test_client.post("/hubfile/upload-github", json=payload).status_code

    assert post({"file_path": "a.uvl"}) == 400
    assert post({"github_url": "https://github.com/o/r"}) == 400
    assert post({"github_url": "https://gitlab.com/o/r", "file_path": "a.uvl"}) == 400
    with patch(FETCH, return_value=_github_body()):
        assert (
            post({"github_url": "https://github.com/o/r", "file_path": "a.pdf"}) == 400
        )


def test_list_github_files_keeps_what_the_hub_takes(
    test_client, make_user, login, takes_models, imports_from_github
):
    with test_client.application.app_context():
        make_user()
    login()
    listing = [
        {"type": "file", "name": "a.uvl"},
        {"type": "file", "name": "README.md"},
        {"type": "dir", "name": "nested.uvl"},
    ]

    with patch(FETCH, return_value=_github_body(payload=listing)) as fetch:
        response = test_client.post(
            "/hubfile/list-github-files",
            json={"github_url": "github.com/o/r", "folder_path": "models"},
        )

    assert response.get_json() == {"files": ["a.uvl"]}
    assert fetch.call_args.args == (
        "https://api.github.com/repos/o/r/contents/models?ref=main",
    )


def test_a_github_import_says_why_it_failed_in_words(
    test_client, make_user, login, takes_models, imports_from_github
):
    """A file GitHub does not have is a 404 with a hint, any other refusal of
    the safe fetch is its own words, and nothing answers an exception's
    text."""
    from splent_framework.fetch import FetchError

    with test_client.application.app_context():
        make_user()
    login()
    payload = {"github_url": "https://github.com/o/r", "file_path": "a.uvl"}

    with patch(
        FETCH,
        side_effect=FetchError("The file could not be fetched (HTTP 404).", status=404),
    ):
        missing = test_client.post("/hubfile/upload-github", json=payload)
    with patch(FETCH, side_effect=FetchError("The file is larger than 10 bytes.")):
        too_big = test_client.post("/hubfile/upload-github", json=payload)
    with patch(FETCH, side_effect=RuntimeError("password=hunter2")):
        broken = test_client.post("/hubfile/upload-github", json=payload)

    assert missing.status_code == 404
    assert "Check repository, branch, and path" in missing.get_json()["message"]
    assert too_big.status_code == 400
    assert too_big.get_json()["message"] == "The file is larger than 10 bytes."
    assert broken.status_code == 500
    assert "hunter2" not in broken.get_data(as_text=True)


GITHUB_ROUTES = {"/hubfile/upload-github", "/hubfile/list-github-files"}


def test_the_github_routes_are_there_when_the_hub_imports_from_github(test_app):
    from splent_io.splent_feature_hubfile.routes import imports_from_github

    rules = {rule.rule for rule in test_app.url_map.iter_rules()}

    if imports_from_github(test_app.config):
        assert GITHUB_ROUTES <= rules
    else:
        assert GITHUB_ROUTES & rules == set()


@pytest.mark.parametrize("imports", [True, False])
def test_the_github_routes_go_with_their_parameter(imports):
    """HUBFILE_GITHUB_IMPORT, as an app registers the blueprint: its two
    routes, or none."""
    from types import SimpleNamespace

    from splent_io.splent_feature_hubfile.routes import serve_github_import

    added = []
    state = SimpleNamespace(
        app=SimpleNamespace(config={"HUBFILE_GITHUB_IMPORT": imports}),
        add_url_rule=lambda rule, view_func, methods: added.append(
            (rule, view_func.__name__, tuple(methods))
        ),
    )

    serve_github_import(state)

    assert {rule for rule, _, _ in added} == (GITHUB_ROUTES if imports else set())
    assert all(methods == ("POST",) for _, _, methods in added)


# ── The upload zone of dataset's form ────────────────────────────────────────


def _zone(test_client, preloaded=None):
    from splent_io.splent_feature_hubfile.hooks import upload_zone

    with test_client.application.test_request_context("/datasets/upload"):
        return str(upload_zone(preloaded or []))


def test_the_upload_zone_fills_datasets_upload_slot():
    # dataset draws the slot in its upload step and asks the provider the
    # zone registers; it names no hubfile markup or script itself.
    from splent_io.splent_feature_hubfile.hooks import upload_zone

    assert upload_zone in get_template_hooks("dataset.form.upload")


def test_without_the_github_import_the_zone_has_no_part_of_it(test_client, monkeypatch):
    monkeypatch.setitem(test_client.application.config, "HUBFILE_GITHUB_IMPORT", False)
    zone = _zone(test_client)

    assert "data-hubfile-github" not in zone
    assert "github_repo_url" not in zone
    assert "data-hubfile-drop" in zone


def test_the_github_import_is_a_tab_that_asks_for_nothing(test_client, monkeypatch):
    # An upload from the computer is the way in; the import from GitHub sits
    # in a tab of its own, and none of its fields reads as required (RU-04).
    monkeypatch.setitem(test_client.application.config, "HUBFILE_GITHUB_IMPORT", True)
    zone = _zone(test_client)

    assert 'data-bs-target="#hubfile_source_device"' in zone
    assert 'data-bs-target="#hubfile_source_github"' in zone
    github = zone[zone.index('id="hubfile_source_github"') :]
    assert "data-hubfile-github" in github
    assert "text-danger" not in github
    assert " required" not in github


def test_the_upload_zone_carries_its_addresses_and_token(test_client):
    zone = _zone(test_client)
    root = re.search(r'<div class="hubfile-upload"[^>]*>', zone).group(0)

    assert 'data-upload-url="/hubfile/upload"' in root
    assert 'data-delete-url="/hubfile/delete"' in root
    assert 'data-clear-url="/hubfile/clear_temp"' in root
    assert re.search(r'data-upload-id="[0-9a-f]{32}"', root)
    assert "data-limits=" in root
    assert "data-csrf-token=" in root
    assert 'data-preloaded="[]"' in root
    assert 'data-file-url="/hubfile/upload-github"' in zone
    assert 'data-list-url="/hubfile/list-github-files"' in zone


def test_the_zone_says_what_it_takes_from_the_limits_of_the_types(
    test_client, takes_models
):
    """The help text, the extensions Dropzone accepts and its limits come
    from the same limits the server checks with."""
    from splent_io.splent_feature_hubfile.hooks import upload_zone

    with test_client.application.test_request_context("/datasets/upload"):
        zone = str(upload_zone([], upload_id="c" * 32))
    limits = json.loads(
        html.unescape(re.search(r'data-limits="([^"]*)"', zone).group(1))
    )
    help_text = " ".join(
        re.search(r"<p[^>]*data-hubfile-help[^>]*>(.*?)</p>", zone, re.S)
        .group(1)
        .split()
    )

    assert 'data-upload-id="cccccccccccccccccccccccccccccccc"' in zone
    assert limits["types"] == [
        {
            "name": "model",
            "label": "test model",
            "extensions": [".uvl", ".txt"],
            "max_bytes": 1024,
        }
    ]
    assert limits["archive"]["max_bytes"] == 64 * 1024
    assert help_text == (
        "Attach .uvl, .txt files (1 KB at most each), or a .zip containing "
        "folders (64 KB at most) - the folder structure inside the zip is kept "
        "in your dataset."
    )


def test_a_zone_that_takes_nothing_says_so(test_client, takes_models, monkeypatch):
    from splent_io.splent_feature_hubfile.hooks import upload_zone

    monkeypatch.setitem(test_client.application.config, "TEST_MODEL_EXTENSIONS", [])
    with test_client.application.test_request_context("/datasets/upload"):
        zone = str(upload_zone([]))

    assert "This site takes no files yet." in zone
    assert "data-hubfile-select" not in zone


def test_drawing_the_zone_writes_nothing(test_client, store, takes_models):
    from splent_io.splent_feature_hubfile.hooks import upload_zone
    from splent_io.splent_feature_hubfile.models import UploadSession

    with test_client.application.test_request_context("/datasets/upload"):
        upload_zone([])
        assert UploadSession.query.count() == 0
    assert not (store / "uploads").exists()


def test_the_staged_files_reach_the_script_as_json_and_never_as_markup(
    test_client,
):
    staged = [{"name": '"><script>alert(1)</script>.uvl', "part": "abc", "size": 3}]

    zone = _zone(test_client, staged)
    value = re.search(r'data-preloaded="([^"]*)"', zone).group(1)

    assert "<script>alert(1)" not in zone
    assert json.loads(html.unescape(value)) == staged


def test_the_upload_zone_draws_its_icons_and_its_own_styles(test_client):
    zone = _zone(test_client)

    assert 'class="splent-icon hubfile-drop-icon' in zone
    assert "ki-duotone" not in zone
    assert "/hubfile/css/hubfile.css" in zone


def test_the_bundle_carries_the_pages_nonce(test_client):
    from splent_io.splent_feature_hubfile.hooks import form_scripts

    with test_client.application.test_request_context("/datasets/upload"):
        tag = str(form_scripts())

    assert re.fullmatch(
        r'<script src="/hubfile/dist/hubfile\.bundle\.js[^"]*" nonce="[^"]+"></script>',
        tag,
    )
