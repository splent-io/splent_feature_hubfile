// The editor of the file workbench on the dataset page
// (templates/hooks/workbench_scripts.html): CodeMirror 5, its simple mode and
// the folding addons the workbench uses, with their stylesheets, which the
// SPLENT toolchain writes to assets/dist/workbench.css. CodeMirror is an npm
// dependency (frontend/package.json) the bundle ships, and nothing of it is
// vendored or served from a CDN.
//
// The workbench's script and the modes the features that know a kind of
// file add (hubfile.workbench.scripts: uvl's mode of UVL) are inline scripts
// that load after this bundle and find CodeMirror as window.CodeMirror, as
// they did when the page loaded it on its own. This feature provides it so
// (splent.provides), and a feature that consumes it says so.
import CodeMirror from "codemirror";
import "codemirror/addon/mode/simple.js";
import "codemirror/addon/fold/foldcode.js";
import "codemirror/addon/fold/foldgutter.js";
import "codemirror/addon/fold/indent-fold.js";
import "codemirror/lib/codemirror.css";
import "codemirror/addon/fold/foldgutter.css";

window.CodeMirror = CodeMirror;
