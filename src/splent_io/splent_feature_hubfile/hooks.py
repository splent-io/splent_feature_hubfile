"""Template hooks for splent_feature_hubfile.

The dataset page (splent_feature_dataset) leaves room for its files; this
feature fills it:

- dataset.view.workbench: the file workbench, as a repository shows its
  files: the files of the dataset always in view, as a tree with a filter
  (a list to pick from on a narrow screen), and the open file beside them,
  its header with what can be done with it and its views as tabs, its
  code first,
- dataset.view.scripts: the workbench's data and its bundle (CodeMirror,
  its styles and its script, assets/js/workbench.js),
- dataset.form.upload(preloaded, upload_id): the upload zone of the upload
  form, a dropzone that stages the files in the upload ``upload_id`` (a new
  one when the form names none) and an import from GitHub, unless
  HUBFILE_GITHUB_IMPORT is false, with the files an import from a URL
  (uvl's) already staged there,
- dataset.form.scripts: this feature's bundle on the upload and edit form,
  ahead of dataset's own, which drives the zone and registers it as the
  provider of dataset's upload contract (window.SPLENT.dataset.uploads).

The workbench opens the file a route chose (g.selected_file, a file's own
page), else the one ``?file=<id>`` names, else the first. Moving to another
file keeps the address of its page in the browser's history.

The workbench shows any file as text. It in turn leaves room for the
features that know a kind of file (uvl, factlabel), so the hub never
imports them:

- hubfile.workbench.panel(kind): what the workbench and the upload zone
  call the files of a hub whose one type is ``kind`` (None when it takes
  several), as {"noun": "file", "nouns": "files", "example": a path for the
  GitHub import, "storage": the prefix of the keys the workbench remembers
  its chosen view under, "key": the key of the file's code view, the
  type's name by default}; uvl's are models, as in uvlhub,
- hubfile.workbench.file_view(hubfile): how the workbench shows a file, as
  {"mode": the CodeMirror mode, "logo": an image of its format for the
  file's header, "label": the name of the format}; a file no feature knows
  is plain text under its type's label,
- hubfile.workbench.export_items(selected_file): <li> entries of the
  Download menu,
- hubfile.workbench.file_urls(hubfile): {format: url} for those entries,
  and for any other button bound to a format (data-workbench-format),
- hubfile.workbench.actions(selected_file): buttons of the file's header,
- hubfile.workbench.uvl_actions(selected_file): the same, the name flamapy
  0.3 filled; it goes in the next minor,
- hubfile.workbench.views(selected_file): another view of the open file,
  a tab beside its code, as {"key": a name, "label": the tab's words,
  "panel": its markup, "actions": the buttons shown beside the tabs while
  it is open} (factlabel's FM Fact Label), or a list of them,
- hubfile.workbench.side_panel(selected_file): a panel under the views,
  the name factlabel 0.7 filled; it goes in the next minor,
- hubfile.workbench.dialogs(selected_file): dialogs the buttons open,
- hubfile.workbench.scripts(dataset): scripts and styles that load after
  CodeMirror, before the page is ready (a CodeMirror mode),
- hubfile.workbench.content(hubfile): fields added to /workbench-content.

On the page, the workbench script sends workbench:loading and
workbench:content events as a file opens, and workbench:view-shown when a
view's tab is opened, for the views to follow; window.WORKBENCH holds the
files and window.workbenchCurrentFileId() names the open one. A link
marked data-workbench-href="<field>" follows that field of the open file's
workbench content, and hides when the file has none; an element marked
data-workbench-format="<format>", and a Download entry, hide on a file
whose file_urls have no such format.
"""

import posixpath
from urllib.parse import quote

from flask import g, has_request_context, render_template, request, url_for
from flask_babel import gettext as _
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


def _selected(dataset, hubfiles):
    """The file the workbench opens: the one a route chose (a file's own
    page), else the one ``?file=<id>`` names, else the first."""
    selected = getattr(g, "selected_file", None)
    if selected is not None and selected.dataset_id == dataset.id:
        return selected
    wanted = request.args.get("file", type=int) if has_request_context() else None
    if wanted is not None:
        chosen = next((hf for hf in hubfiles if hf.id == wanted), None)
        if chosen is not None:
            return chosen
    return hubfiles[0] if hubfiles else None


def file_tree(hubfiles) -> dict:
    """The files as the folders they were uploaded in: a node is
    {"name", "path", "folders": [nodes], "files": [hubfiles]}, its folders
    and its files each in the order of their names, as a repository lists
    them."""
    root = {"name": "", "path": "", "folders": {}, "files": []}
    for hubfile in hubfiles:
        node = root
        for part in (p for p in (hubfile.directory_path or "").split("/") if p):
            path = f"{node['path']}/{part}" if node["path"] else part
            node = node["folders"].setdefault(
                part, {"name": part, "path": path, "folders": {}, "files": []}
            )
        node["files"].append(hubfile)

    def ordered(node):
        return {
            "name": node["name"],
            "path": node["path"],
            "folders": [
                ordered(node["folders"][name])
                for name in sorted(node["folders"], key=str.lower)
            ],
            "files": sorted(node["files"], key=lambda f: f.name.lower()),
        }

    return ordered(root)


def file_groups(tree) -> list[dict]:
    """The files of ``tree`` folder by folder, in the order the tree shows
    them: [{"path": the folder, "" at the top, "files": [hubfiles]}], for
    the list a narrow screen picks from."""
    groups = []

    def walk(node):
        if node["files"]:
            groups.append({"path": node["path"], "files": node["files"]})
        for child in node["folders"]:
            walk(child)

    walk(tree)
    return groups


def workbench_views(selected_file) -> list[dict]:
    """The views of the open file the features that know it add beside its
    code (hubfile.workbench.views), each {"key", "label", "panel",
    "actions"}, in the order they registered."""
    views = []
    for hook in get_template_hooks("hubfile.workbench.views"):
        found = hook(selected_file) or []
        for view in [found] if isinstance(found, dict) else found:
            if view and view.get("key") and view.get("panel"):
                views.append(
                    {
                        "key": str(view["key"]),
                        "label": view.get("label") or str(view["key"]),
                        "panel": Markup(view["panel"]),
                        "actions": Markup(view.get("actions") or ""),
                    }
                )
    return views


def _file_state(hubfile, files_path_of_dataset) -> dict:
    """What the workbench's script knows of a file: where its page is (under
    the dataset's landing once it is published, its owner's view of the
    draft until then), how it is shown, and the address of each format it
    downloads as."""
    if files_path_of_dataset:
        view_url = files_path_of_dataset + quote(hubfile.name)
    else:
        view_url = url_for(
            "hubfile.view_unsynchronized_file",
            dataset_id=hubfile.dataset_id,
            file_id=hubfile.id,
        )
    download_url = url_for("hubfile.download_file", file_id=hubfile.id)
    export_urls = {"file": download_url}
    for hook in get_template_hooks("hubfile.workbench.file_urls"):
        export_urls.update(hook(hubfile) or {})
    return {
        "id": hubfile.id,
        "name": hubfile.name,
        "directoryPath": hubfile.directory_path,
        "relativePath": hubfile.relative_path,
        "sizeHuman": hubfile.get_formatted_size(),
        "viewUrl": view_url,
        "downloadUrl": download_url,
        "contentUrl": url_for("hubfile.workbench_content", file_id=hubfile.id),
        "view": file_view(hubfile),
        "exportUrls": export_urls,
    }


def workbench_state(context) -> dict:
    """window.WORKBENCH, which the workbench's script reads from the page:
    the files, the open one, the key of its code view and where the chosen
    view is remembered (hooks.workbench_panel), and the words the script
    writes."""
    dataset, panel = context["dataset"], context["panel"]
    selected = context["selected_file"]
    return {
        "datasetId": dataset.id,
        "datasetTitle": dataset.ds_meta_data.title,
        "files": [_file_state(f, context["files_path"]) for f in context["hubfiles"]],
        "initialFileId": selected.id if selected else None,
        "panelKey": panel["key"],
        "panelStorage": panel["storage"],
        "words": {
            "copied": _("Copied!"),
            "failed": _("The %(noun)s could not be loaded.", noun=panel["noun"]),
        },
    }


def _context(dataset):
    """The files and the open one, what the workbench calls them, and where
    their pages are (a draft's, its owner's, have none of their own)."""
    from splent_io.splent_feature_hubfile.services import files_path

    hubfiles = dataset.files()
    tree = file_tree(hubfiles)
    return {
        "dataset": dataset,
        "hubfiles": hubfiles,
        "selected_file": _selected(dataset, hubfiles),
        "tree": tree,
        "file_groups": file_groups(tree),
        "file_view": file_view,
        "panel": workbench_panel(),
        "files_path": files_path(dataset),
    }


def workbench(dataset):
    context = _context(dataset)
    if not context["hubfiles"]:
        return ""  # the dataset page shows its "No models" card
    return render_template(
        "hooks/workbench.html",
        views=workbench_views(context["selected_file"]),
        **context,
    )


def workbench_scripts(dataset):
    context = _context(dataset)
    if not context["hubfiles"]:
        return ""
    return render_template(
        "hooks/workbench_scripts.html", state=workbench_state(context), **context
    )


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


register_template_hook("dataset.view.workbench", workbench)
register_template_hook("dataset.view.scripts", workbench_scripts)
register_template_hook("dataset.form.upload", upload_zone)
register_template_hook("dataset.form.scripts", form_scripts)
