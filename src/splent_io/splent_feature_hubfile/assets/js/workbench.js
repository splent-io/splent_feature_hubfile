// The file workbench of the dataset page (templates/hooks/workbench.html and
// workbench_scripts.html): CodeMirror 5, its simple mode and the folding
// addons the workbench uses, their stylesheets and the workbench's own
// (assets/css/workbench.css), which the SPLENT toolchain writes to
// assets/dist/workbench.css, and the workbench's script (workbench_view.js).
// CodeMirror is an npm dependency (frontend/package.json) the bundle ships,
// and nothing of it is vendored or served from a CDN.
//
// The modes the features that know a kind of file add
// (hubfile.workbench.scripts: uvl's mode of UVL) load after this bundle and
// find CodeMirror as window.CodeMirror. This feature provides it so
// (splent.provides), and a feature that consumes it says so. The workbench
// opens its first file once the page is parsed, when those modes are there.
import CodeMirror from "codemirror";
import "codemirror/addon/mode/simple.js";
import "codemirror/addon/fold/foldcode.js";
import "codemirror/addon/fold/foldgutter.js";
import "codemirror/addon/fold/indent-fold.js";
import "codemirror/lib/codemirror.css";
import "codemirror/addon/fold/foldgutter.css";
import "../css/workbench.css";

import { initWorkbench } from "./workbench_view.js";

window.CodeMirror = CodeMirror;

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initWorkbench);
} else {
    initWorkbench();
}
