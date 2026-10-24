"""Functional tests for splent_feature_hubfile: the file routes, who may read
a file, the upload staging endpoints and the workbench on the dataset page,
including the room it leaves for the domain features."""

import html
import io
import json
import os
import re
import zipfile
from unittest.mock import MagicMock, patch

import pytest
from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)


def _public_file(test_client, make_user, make_dataset, make_hubfile, **kwargs):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, **kwargs)
        hubfile = make_hubfile(
            dataset, name="model.uvl", content="features\n    Pizza\n"
        )
        make_hubfile(dataset, name="other.uvl")
        return dataset.id, hubfile.id


@pytest.fixture
def isolated_hooks(monkeypatch):
    """Register hooks for one test only."""
    monkeypatch.setattr(
        template_hooks, "_hooks", {k: list(v) for k, v in template_hooks._hooks.items()}
    )


# ── The workbench on the dataset page ────────────────────────────────────────


def test_dataset_page_shows_the_workbench(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    assert "No models in this dataset yet" not in body
    assert 'id="uvlEditor"' in body
    assert 'id="file-tree"' in body
    assert "2 models" in body
    # CodeMirror ships with the feature: the page asks no other site.
    assert "/hubfile/vendor/npm/codemirror/lib/codemirror.js" in body
    assert "cdn.jsdelivr.net/npm/codemirror" not in body
    # Without a side panel (factlabel adds one) the UVL panel takes the
    # whole width.
    if not get_template_hooks("hubfile.workbench.side_panel"):
        assert 'class="col-lg-12 col-12 workbench-uvl-row"' in body


def test_a_file_url_opens_that_file(test_client, make_user, make_dataset, make_hubfile):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    response = test_client.get("/doi/10.1234/test1/files/model.uvl")

    assert response.status_code == 200
    body = response.data.decode()
    assert f"initialFileId: {file_id}" in body
    # dataset's breadcrumb names the file the route chose, whatever classes
    # it draws the entry with.
    assert re.search(r'<li class="breadcrumb-item[^"]*"[^>]*>model\.uvl</li>', body)
    assert "file_view_cookie=" in response.headers["Set-Cookie"]


def test_an_unknown_file_or_doi_is_404(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    assert test_client.get("/doi/10.1234/test1/files/nope.uvl").status_code == 404
    assert test_client.get("/doi/10.9/none/files/model.uvl").status_code == 404


def test_domain_features_extend_the_workbench(
    test_client, make_user, make_dataset, make_hubfile, isolated_hooks
):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)
    register_template_hook(
        "hubfile.workbench.export_items",
        lambda f: '<li><a class="dropdown-item" href="#" data-export="splot">SPLOT</a></li>',
    )
    register_template_hook(
        "hubfile.workbench.file_urls", lambda f: {"splot": f"/splot/{f.id}"}
    )
    register_template_hook(
        "hubfile.workbench.uvl_actions",
        lambda f: f'<a id="ide" data-workbench-href="ide_url" href="/ide/{f.id}">IDE</a>',
    )
    register_template_hook(
        "hubfile.workbench.side_panel",
        lambda f: '<div class="col-lg-5 col-12" data-panel-col="extra">'
        '<div class="card panel-section" data-panel-key="extra">side</div></div>',
    )
    register_template_hook(
        "hubfile.workbench.content", lambda f: {"ide_url": f"/ide/{f.id}"}
    )

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    content = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()

    assert 'data-export="splot"' in body
    assert f'"splot": "/splot/{file_id}"' in body
    assert f'href="/ide/{file_id}"' in body
    assert 'data-panel-key="extra"' in body
    assert 'class="col-lg-7 col-12 workbench-uvl-row"' in body
    assert content["ide_url"] == f"/ide/{file_id}"


# ── Reading a file ───────────────────────────────────────────────────────────


def test_workbench_content(test_client, make_user, make_dataset, make_hubfile):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    data = test_client.get(f"/hubfiles/{file_id}/workbench-content").get_json()

    assert data["name"] == "model.uvl"
    assert data["uvl"] == "features\n    Pizza\n"
    assert data["download_url"] == f"/hubfiles/download/{file_id}"
    assert data["raw_url"] == f"/hubfiles/raw/{file_id}/model.uvl"
    assert data["view_url"] == "/doi/10.1234/test1/files/model.uvl"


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
    assert raw.content_type == "text/plain; charset=utf-8"
    assert raw.headers["Access-Control-Allow-Origin"] in (
        "*",
        "https://ide.flamapy.org",
    )
    assert by_doi.data == raw.data
    assert by_doi.content_type == "text/plain; charset=utf-8"


def test_raw_refuses_a_wrong_filename(
    test_client, make_user, make_dataset, make_hubfile
):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    assert test_client.get(f"/hubfiles/raw/{file_id}/other-name.uvl").status_code == 400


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
        f"/hubfile/to_latex/{file_id}",
        f"/hubfile/to_latex_zip/{file_id}",
    ]

    assert [test_client.get(u).status_code for u in urls] == [404] * 5
    login("other@example.com")
    assert [test_client.get(u).status_code for u in urls] == [404] * 5
    assert (
        test_client.get(
            f"/datasets/unsynchronized/{dataset_id}/files/{file_id}"
        ).status_code
        == 404
    )
    test_client.get("/logout")
    login()
    assert [test_client.get(u).status_code for u in urls] == [200] * 5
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


# ── LaTeX ────────────────────────────────────────────────────────────────────


def test_latex_content_and_zip(test_client, make_user, make_dataset, make_hubfile):
    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)

    content = test_client.get(f"/hubfile/to_latex/{file_id}").get_json()
    zipped = test_client.get(f"/hubfile/to_latex_zip/{file_id}?include_document=true")

    assert content["filename"] == "model.tex"
    assert content["content"].startswith("\\usepackage{uvlhighlight}")
    assert "features\n    Pizza" in content["content"]
    assert zipped.mimetype == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zipped.data)) as zf:
        names = zf.namelist()
        assert "model.tex" in names
        assert "\\begin{document}" in zf.read("model.tex").decode()
        # The uvlhighlight package travels with it, with its licence.
        assert "uvlhighlight/uvlhighlight.sty" in names
        assert "uvlhighlight/LICENSE.txt" in names


def test_latex_of_a_missing_file_is_404(test_client):
    assert test_client.get("/hubfile/to_latex_zip/999").status_code == 404


def test_the_latex_zip_says_when_uvlhighlight_is_missing(
    test_client, make_user, make_dataset, make_hubfile, tmp_path, monkeypatch
):
    # Without the package the .tex does not compile: a ZIP without it used
    # to look complete.
    from splent_io.splent_feature_hubfile import routes

    _, file_id = _public_file(test_client, make_user, make_dataset, make_hubfile)
    monkeypatch.setattr(routes, "UVLHIGHLIGHT_DIR", tmp_path / "missing")

    response = test_client.get(f"/hubfile/to_latex_zip/{file_id}")

    assert response.status_code == 500
    assert "uvlhighlight" in response.get_json()["error"]


def test_uvlhighlight_ships_with_its_licence():
    from splent_io.splent_feature_hubfile.routes import UVLHIGHLIGHT_DIR

    assert (UVLHIGHLIGHT_DIR / "uvlhighlight.sty").is_file()
    licence = (UVLHIGHLIGHT_DIR / "LICENSE.txt").read_text()
    assert "LaTeX Project Public License" in licence


# ── The workbench's own assets and icons ─────────────────────────────────────


def test_the_workbench_draws_the_uvl_logo_of_the_feature(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    logo = re.search(r'<img src="([^"]*uvl_logo\.svg[^"]*)"', body).group(1)

    assert logo.startswith("/hubfile/vendor/uvl/uvl_logo.svg")
    assert test_client.get(logo).status_code == 200


def test_the_workbench_buttons_are_feather_icons_with_names(
    test_client, make_user, make_dataset, make_hubfile
):
    _public_file(test_client, make_user, make_dataset, make_hubfile)

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    buttons = re.findall(
        r"<button\b[^>]*hubfile-icon-btn[^>]*>.*?</button>", body, re.S
    )

    assert len(buttons) == 5  # previous, next, collapse, copy, export
    for button in buttons:
        assert "aria-label=" in button.split(">", 1)[0], button
        assert "data-feather=" in button
    for dialog in ("latexExportModal", "latexViewModal"):
        start = body.index(f'id="{dialog}"')
        assert 'class="btn-close"' in body[start : start + 600]


# ── Upload staging ───────────────────────────────────────────────────────────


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


def test_upload_delete_and_clear_the_temp_folder(
    test_client, make_user, login, storage
):
    with test_client.application.app_context():
        user = make_user()
        temp = user.temp_folder()
    login()

    uploaded = test_client.post(
        "/hubfile/upload",
        data={"uuid": "abc", "file": (io.BytesIO(b"features\n    Root"), "m.uvl")},
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 200
    assert uploaded.get_json()["filename"] == "abc_m.uvl"
    assert os.path.isfile(os.path.join(temp, "abc_m.uvl"))

    assert test_client.post("/hubfile/delete", json={}).status_code == 400
    assert (
        test_client.post("/hubfile/delete", json={"filename": "nope"}).status_code
        == 404
    )
    assert (
        test_client.post("/hubfile/delete", json={"filename": "abc_m.uvl"}).status_code
        == 200
    )
    assert not os.path.exists(os.path.join(temp, "abc_m.uvl"))

    open(os.path.join(temp, "leftover.uvl"), "w").close()
    assert test_client.post("/hubfile/clear_temp").status_code == 200
    assert os.listdir(temp) == []


def _github_response(status=200, content=b"features\n    Root", payload=None):
    resp = MagicMock(status_code=status, content=content)
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_upload_from_github_saves_the_raw_file(test_client, make_user, login, storage):
    with test_client.application.app_context():
        temp = make_user().temp_folder()
    login()

    with patch(
        "splent_io.splent_feature_hubfile.routes.requests.get",
        return_value=_github_response(),
    ) as get:
        response = test_client.post(
            "/hubfile/upload-github",
            json={
                "github_url": "https://github.com/o/r.git",
                "branch": "dev",
                "file_path": "m/a.uvl",
            },
        )

    assert response.status_code == 200
    get.assert_called_once_with(
        "https://raw.githubusercontent.com/o/r/dev/m/a.uvl", timeout=10
    )
    saved = response.get_json()["filename"]
    assert saved.endswith("_a.uvl") and os.path.isfile(os.path.join(temp, saved))


def test_upload_from_github_validates_its_input(test_client, make_user, login):
    with test_client.application.app_context():
        make_user()
    login()

    def post(payload):
        return test_client.post("/hubfile/upload-github", json=payload).status_code

    assert post({"file_path": "a.uvl"}) == 400
    assert post({"github_url": "https://github.com/o/r"}) == 400
    assert post({"github_url": "https://gitlab.com/o/r", "file_path": "a.uvl"}) == 400
    with patch(
        "splent_io.splent_feature_hubfile.routes.requests.get",
        return_value=_github_response(),
    ):
        assert (
            post({"github_url": "https://github.com/o/r", "file_path": "a.txt"}) == 400
        )


def test_list_github_files_keeps_only_uvl(test_client, make_user, login):
    with test_client.application.app_context():
        make_user()
    login()
    listing = [
        {"type": "file", "name": "a.uvl"},
        {"type": "file", "name": "README.md"},
        {"type": "dir", "name": "nested.uvl"},
    ]

    with patch(
        "splent_io.splent_feature_hubfile.routes.requests.get",
        return_value=_github_response(payload=listing),
    ):
        response = test_client.post(
            "/hubfile/list-github-files",
            json={"github_url": "github.com/o/r", "folder_path": "models"},
        )

    assert response.get_json() == {"files": ["a.uvl"]}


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


def test_the_upload_zone_carries_its_addresses_and_token(test_client):
    zone = _zone(test_client)
    root = re.search(r'<div class="hubfile-upload"[^>]*>', zone).group(0)

    assert 'data-upload-url="/hubfile/upload"' in root
    assert 'data-delete-url="/hubfile/delete"' in root
    assert 'data-clear-url="/hubfile/clear_temp"' in root
    assert "data-csrf-token=" in root
    assert 'data-preloaded="[]"' in root
    assert 'data-file-url="/hubfile/upload-github"' in zone
    assert 'data-list-url="/hubfile/list-github-files"' in zone


def test_the_staged_files_reach_the_script_as_json_and_never_as_markup(
    test_client,
):
    staged = [
        {
            "name": '"><script>alert(1)</script>.uvl',
            "serverFilename": "abc_x.uvl",
            "size": 3,
            "uuid": "abc",
        }
    ]

    zone = _zone(test_client, staged)
    value = re.search(r'data-preloaded="([^"]*)"', zone).group(1)

    assert "<script>alert(1)" not in zone
    assert json.loads(html.unescape(value)) == staged


def test_the_upload_zone_draws_feather_icons_and_its_own_styles(test_client):
    zone = _zone(test_client)

    assert 'data-feather="upload-cloud"' in zone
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
