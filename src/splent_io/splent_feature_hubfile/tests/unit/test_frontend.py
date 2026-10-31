"""Dropzone and CodeMirror are npm dependencies the feature's bundles ship
(SD-01), and nothing of them is vendored.

They were copies in assets/vendor/npm: Dropzone resolved by the legacy
webpack.config.js, CodeMirror's files loaded one by one by the workbench.
"""

import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
ROOT = PACKAGE.parents[2]
FRONTEND = json.loads((ROOT / "frontend" / "package.json").read_text())


def test_dropzone_and_codemirror_are_dependencies_of_frontend():
    assert FRONTEND["dependencies"] == {"codemirror": "5.65.16", "dropzone": "5.9.3"}
    assert FRONTEND["splent"]["entries"] == {
        "hubfile": "./js/scripts.js",
        "workbench": "./js/workbench.js",
    }
    assert not (PACKAGE / "assets" / "vendor").exists()
    assert not (PACKAGE / "assets" / "js" / "webpack.config.js").exists()


def test_the_workbench_provides_the_codemirror_it_bundles():
    assert FRONTEND["splent"]["provides"] == {
        "CodeMirror": {"kind": "lib", "global": "CodeMirror", "version": "5.65.16"}
    }
    workbench = (PACKAGE / "assets" / "js" / "workbench.js").read_text()
    assert "window.CodeMirror = CodeMirror;" in workbench


def test_the_workbench_runs_no_inline_script():
    """Its data comes as JSON, its script and styles in the bundle, so a
    strict content security policy runs it as it is."""
    text = (PACKAGE / "templates" / "hooks" / "workbench_scripts.html").read_text()
    data = text.index('type="application/json" id="workbench-data"')
    bundle = text.index("filename='workbench.bundle.js'")
    assert data < bundle
    # Every script of the template is the data or a file.
    for tag in re.findall(r"<script\b[^>]*>", text):
        assert "src=" in tag or 'type="application/json"' in tag, tag
    assert "<style" not in text
    assert "subfolder='vendor'" not in text
    workbench = (PACKAGE / "templates" / "hooks" / "workbench.html").read_text()
    assert "filename='workbench.css'" in workbench
    assert "<script" not in workbench and "style=" not in workbench


def test_the_bundle_carries_the_workbench_s_script_and_styles():
    entry = (PACKAGE / "assets" / "js" / "workbench.js").read_text()
    assert 'import "../css/workbench.css";' in entry
    assert 'from "./workbench_view.js";' in entry
