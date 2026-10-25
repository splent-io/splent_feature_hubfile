"""Template hooks for splent_feature_hubfile.

The dataset page (splent_feature_dataset) leaves room for its files; this
feature fills it:

- dataset.view.meta: the file tree in the metadata column,
- dataset.view.workbench: the file picker, the panel that shows the open
  file and its exports,
- dataset.view.scripts: CodeMirror and the workbench's own script,
- dataset.form.upload(preloaded, upload_id): the upload zone of the upload
  form, a dropzone that stages the files in the upload ``upload_id`` (a new
  one when the form names none) and an import from GitHub, unless
  HUBFILE_GITHUB_IMPORT is false, with the files an import from a URL
  (uvl's) already staged there,
- dataset.form.scripts: this feature's bundle on the upload and edit form,
  ahead of dataset's own, which drives the zone and registers it as the
  provider of dataset's upload contract (window.SPLENT.dataset.uploads).

The workbench shows any file as text. It in turn leaves room for the
features that know a kind of file (uvl, factlabel), so the hub never
imports them:

- hubfile.workbench.panel(kind): what the workbench and the upload zone
  call the files of a hub whose one type is ``kind`` (None when it takes
  several), as {"noun": "file", "nouns": "files", "example": a path for the
  GitHub import, "storage": the prefix of the keys the workbench remembers
  its collapsed panels under, "key": the key of the file's panel, the
  type's name by default}; uvl's are models, as in uvlhub,
- hubfile.workbench.file_view(hubfile): how the panel shows a file, as
  {"mode": the CodeMirror mode, "logo": an image for the panel's header,
  "label": the name of the format}; a file no feature knows is plain text
  under its type's label,
- hubfile.workbench.export_items(selected_file): <li> entries of the export menu,
- hubfile.workbench.file_urls(hubfile): {format: url} for those entries,
  and for any other button bound to a format (data-workbench-format),
- hubfile.workbench.actions(selected_file): buttons of the panel's header,
- hubfile.workbench.uvl_actions(selected_file): the same, the name flamapy
  0.3 filled; it goes in the next minor,
- hubfile.workbench.side_panel(selected_file): a panel beside the file's,
- hubfile.workbench.dialogs(selected_file): dialogs the buttons open,
- hubfile.workbench.scripts(dataset): scripts and styles that load after
  CodeMirror and before the workbench's script (a CodeMirror mode),
- hubfile.workbench.content(hubfile): fields added to /workbench-content.

On the page, the workbench script sends workbench:loading, workbench:content
and workbench:panel-toggled events for the side panels to follow. A link
marked data-workbench-href="<field>" follows that field of the open file's
workbench content, and hides when the file has none; an element marked
data-workbench-format="<format>", and an export entry, hide on a file whose
file_urls have no such format.
"""

import posixpath

from flask import g, render_template, url_for
from markupsafe import Markup

from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)
from splent_framework.managers.security_headers_manager import csp_nonce


def file_view(hubfile) -> dict:
    """How the workbench shows ``hubfile``: as plain text under the label of
    its type, or as the features that know it say
    (hubfile.workbench.file_view)."""
    from splent_io.splent_feature_hubfile.artifacts import get_type, type_of

    kind = get_type(type_of(hubfile))
    label = kind.label if kind else "file"
    view = {"mode": None, "logo": None, "label": label[:1].upper() + label[1:]}
    for hook in get_template_hooks("hubfile.workbench.file_view"):
        view.update(hook(hubfile) or {})
    return view


def workbench_panel() -> dict:
    """What the workbench and the upload zone call the files of the hub, and
    the key of the workbench's panel: those of the one type the hub takes,
    the panel keyed by its name ("uvl" in uvlhub), or "file" when it takes
    several; files, unless the feature that knows the type says otherwise
    (hubfile.workbench.panel)."""
    from splent_io.splent_feature_hubfile.artifacts import GENERIC, artifact_types

    kinds = artifact_types()
    kind = kinds[0] if len(kinds) == 1 else None
    extensions = [e for k in kinds for e in k.extensions() if e != "*"]
    panel = {
        "key": kind.name if kind else GENERIC,
        "noun": "file",
        "nouns": "files",
        "example": f"data/file{extensions[0]}" if extensions else "data/readings.csv",
        "storage": "hubfile.workbench",
    }
    for hook in get_template_hooks("hubfile.workbench.panel"):
        panel.update(hook(kind) or {})
    return panel


def _context(dataset):
    """The files and the open one: what the route chose, else the first;
    what the workbench calls them, and where their pages are (a draft's,
    its owner's, have none of their own)."""
    from splent_io.splent_feature_hubfile.services import files_path

    hubfiles = dataset.files()
    selected = getattr(g, "selected_file", None)
    if selected is None or selected.dataset_id != dataset.id:
        selected = hubfiles[0] if hubfiles else None
    return {
        "dataset": dataset,
        "hubfiles": hubfiles,
        "selected_file": selected,
        "file_view": file_view,
        "panel": workbench_panel(),
        "files_path": files_path(dataset),
    }


def file_tree(dataset):
    return render_template("hooks/file_tree.html", **_context(dataset))


def workbench(dataset):
    context = _context(dataset)
    if not context["hubfiles"]:
        return ""  # the dataset page shows its "No models" card
    return render_template("hooks/workbench.html", **context)


def workbench_scripts(dataset):
    return render_template("hooks/workbench_scripts.html", **_context(dataset))


def upload_zone(preloaded, upload_id=None):
    """The zone, drawn with the upload it stages in and what it takes: the
    extensions and the largest file of each type and of a ZIP, which its
    Dropzone settings and its help text come from (artifacts.py). Drawing
    it writes nothing: the upload is made when its first file comes."""
    from splent_io.splent_feature_hubfile.artifacts import size_text, upload_limits
    from splent_io.splent_feature_hubfile.routes import imports_from_github
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    example = workbench_panel()["example"]
    return render_template(
        "hooks/upload_zone.html",
        preloaded=preloaded or [],
        upload_id=upload_id or new_upload_id(),
        limits=upload_limits(),
        size_text=size_text,
        github_import=imports_from_github(),
        github_path=f"{example} or {posixpath.dirname(example)}/",
    )


def form_scripts():
    src = url_for("hubfile.assets", subfolder="dist", filename="hubfile.bundle.js")
    return Markup('<script src="{}" nonce="{}"></script>').format(src, csp_nonce())


register_template_hook("dataset.view.meta", file_tree, order=10)
register_template_hook("dataset.view.workbench", workbench)
register_template_hook("dataset.view.scripts", workbench_scripts)
register_template_hook("dataset.form.upload", upload_zone)
register_template_hook("dataset.form.scripts", form_scripts)
