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


def test_the_workbench_loads_its_bundle_before_any_inline_script():
    text = (PACKAGE / "templates" / "hooks" / "workbench_scripts.html").read_text()
    bundle = text.index("filename='workbench.bundle.js'")
    assert text.index("filename='workbench.css'") < bundle
    inline = re.search(r"<script(?![^>]*\bsrc=)", text)
    assert inline and bundle < inline.start()
    assert "subfolder='vendor'" not in text
