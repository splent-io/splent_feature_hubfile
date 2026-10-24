"""Template hooks for splent_feature_hubfile.

The dataset page (splent_feature_dataset) leaves room for its files; this
feature fills it:

- dataset.view.meta: the file tree in the metadata column,
- dataset.view.workbench: the model picker, the UVL panel and its exports,
- dataset.view.scripts: CodeMirror and the workbench's own script,
- dataset.form.upload(preloaded, upload_id): the upload zone of the upload
  form, a dropzone that stages the files in the upload ``upload_id`` (a new
  one when the form names none) and an import from GitHub, with the files
  dataset's import from a URL already staged there,
- dataset.form.scripts: this feature's bundle on the upload and edit form,
  ahead of dataset's own, which drives the zone and registers it as the
  provider of dataset's upload contract (window.SPLENT.dataset.uploads).

The workbench in turn leaves room for the domain features (flamapy,
factlabel), so the hub never imports them:

- hubfile.workbench.export_items(selected_file): <li> entries of the export menu,
- hubfile.workbench.file_urls(hubfile): {format: url} for those entries,
- hubfile.workbench.uvl_actions(selected_file): buttons of the UVL panel,
- hubfile.workbench.side_panel(selected_file): a panel beside the UVL one,
- hubfile.workbench.content(hubfile): fields added to /workbench-content.

On the page, the workbench script sends workbench:loading, workbench:content
and workbench:panel-toggled events for the side panels to follow.
"""

from flask import g, render_template, url_for
from markupsafe import Markup

from splent_framework.hooks.template_hooks import register_template_hook
from splent_framework.managers.security_headers_manager import csp_nonce


def _context(dataset):
    """The files and the open one: what the route chose, else the first."""
    hubfiles = dataset.files()
    selected = getattr(g, "selected_file", None)
    if selected is None or selected.dataset_id != dataset.id:
        selected = hubfiles[0] if hubfiles else None
    return {
        "dataset": dataset,
        "hubfiles": hubfiles,
        "selected_file": selected,
        "uvl_content": None,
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
    from splent_io.splent_feature_hubfile.uploads import new_upload_id

    return render_template(
        "hooks/upload_zone.html",
        preloaded=preloaded or [],
        upload_id=upload_id or new_upload_id(),
        limits=upload_limits(),
        size_text=size_text,
    )


def form_scripts():
    src = url_for("hubfile.assets", subfolder="dist", filename="hubfile.bundle.js")
    return Markup('<script src="{}" nonce="{}"></script>').format(src, csp_nonce())


register_template_hook("dataset.view.meta", file_tree, order=10)
register_template_hook("dataset.view.workbench", workbench)
register_template_hook("dataset.view.scripts", workbench_scripts)
register_template_hook("dataset.form.upload", upload_zone)
register_template_hook("dataset.form.scripts", form_scripts)
