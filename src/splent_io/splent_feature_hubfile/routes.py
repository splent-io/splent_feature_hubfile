import json
import posixpath
import uuid as uuid_module
from urllib.parse import urlencode

from flask import (
    abort,
    current_app,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import gettext as _
from flask_login import current_user
from splent_framework.db import db
from splent_framework.fetch import FetchError, fetch
from splent_framework.hooks.template_hooks import get_template_hooks
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import login_required
from splent_io.splent_feature_hubfile import artifacts, hubfile_bp
from splent_io.splent_feature_hubfile.storage import StorageService
from splent_io.splent_feature_hubfile.uploads import UploadError

hubfile_view_record_service = service_proxy("HubfileViewRecordService")
hubfile_download_record_service = service_proxy("HubfileDownloadRecordService")

doi_mapping_service = service_proxy("DOIMappingService")
hubfile_service = service_proxy("HubfileService")
upload_service = service_proxy("UploadSessionService")
dataset_service = service_proxy("DataSetService")
# Who may read a dataset, and so its files: dataset's one rule (DS-2).
dataset_access = service_proxy("DatasetAccessPolicy")

#: What an address a file had before it was renamed answers (DM-10): a
#: permanent redirect that keeps the method.
RENAMED = 308

#: The types a raw address answers as what they are: files a browser shows
#: without running anything in them. Any other file is text.
RAW_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

#: The raw addresses of a file (raw_headers).
RAW_ENDPOINTS = (
    "hubfile.raw_file",
    "hubfile.raw_uvl",
    "hubfile.doi_file_raw",
    "hubfile.record_file_raw",
)


def _render_dataset_with_file(dataset, selected_file):
    """The dataset page with ``selected_file`` open in the workbench.

    The page belongs to the dataset feature; the workbench, which this feature
    draws through its hooks, reads the selection from ``g``.
    """
    g.selected_file = selected_file
    return render_template(
        "dataset/view_dataset.html",
        selected_file=selected_file,
        hubfiles=dataset.files(),
        dataset=dataset,
    )


# ── Uploads under way (uploads.py) ───────────────────────────────────────────
#
# The zone stages each file in its upload, the upload_id it was drawn with,
# as it is dropped: checked, unpacked if it is a ZIP, and refused with the
# reason if the hub does not take it. The form then names the parts it keeps.


def _refused(error: UploadError):
    db.session.rollback()
    return jsonify({"message": str(error)}), error.status


def _staged_answer(upload, part, staged, message):
    return (
        jsonify(
            {
                "message": message,
                "upload_id": upload.id,
                "part": part,
                # The zone's earlier name for the part.
                "filename": part,
                "files": [file.to_dict() for file in staged],
            }
        ),
        200,
    )


@hubfile_bp.route("/hubfile/upload", methods=["POST"])
@login_required
def upload_file():
    """Stage one file in the upload ``upload_id`` as the part ``uuid``."""
    file = request.files.get("file")
    part = request.form.get("uuid")

    if not file:
        return jsonify({"message": "No file uploaded"}), 400
    if not part:
        return jsonify({"message": "UUID is missing"}), 400

    try:
        upload = upload_service.open(current_user, request.form.get("upload_id"))
        staged = upload_service.stage_stream(upload, part, file)
        db.session.commit()
    except UploadError as error:
        return _refused(error)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("The upload of a file failed")
        return jsonify({"message": "The file could not be stored."}), 500

    count = len(staged)
    message = (
        f"{count} files staged from {file.filename}"
        if artifacts.is_archive(file.filename or "")
        else f"{file.filename} uploaded successfully"
    )
    return _staged_answer(upload, part, staged, message)


def upload_request_limit():
    """The most bytes an upload request may carry: the largest file a type
    takes, or a ZIP, and the room the form needs around it (artifacts.py).
    None keeps the app's MAX_CONTENT_LENGTH."""
    return artifacts.upload_limits()["request_max_bytes"]


def too_large_answer():
    """The 413 of an upload, naming the largest file it takes."""
    limits = artifacts.upload_limits()
    sizes = [kind["max_bytes"] for kind in limits["types"]]
    sizes.append(limits["archive"]["max_bytes"])
    largest = max((size for size in sizes if size), default=None)
    text = f"the {artifacts.size_text(largest)} " if largest else ""
    return (
        jsonify(
            {
                "message": f"The file is larger than {text}an upload takes.",
                "code": "file_too_large",
            }
        ),
        413,
    )


@hubfile_bp.errorhandler(413)
def too_large(error):
    """A request over the cap of the upload (or the app's), as the JSON the
    zone shows on the file instead of a page."""
    return too_large_answer()


# ── The import from GitHub ───────────────────────────────────────────────────
#
# Served while HUBFILE_GITHUB_IMPORT is true, the default: the routes are
# added as an app registers the blueprint (serve_github_import), and the
# upload zone draws its part of the import only then.


def imports_from_github(config=None) -> bool:
    """Whether the hub imports files from GitHub (HUBFILE_GITHUB_IMPORT):
    from ``config`` (app.config) when given, else the app's."""
    config = current_app.config if config is None else config
    return bool(config.get("HUBFILE_GITHUB_IMPORT", True))


#: Where an import from GitHub may read: the raw files and the API.
GITHUB_HOSTS = ("raw.githubusercontent.com", "api.github.com")
#: The most a folder listing of the API may weigh.
GITHUB_LISTING_MAX_BYTES = 2 * 1024 * 1024
#: The most a file may weigh when its type sets no limit.
GITHUB_FILE_MAX_BYTES = 50 * 1024 * 1024


def _from_github(url: str, max_bytes: int, not_found: str):
    """(the body at ``url``, None), or (None, the answer saying why not).

    Through the framework's safe fetch: GitHub's hosts only, never more than
    ``max_bytes``, and the reason in words a person reads, never the text of
    an exception."""
    try:
        body = fetch(
            url,
            allowed_hosts=GITHUB_HOSTS,
            max_bytes=max_bytes,
            timeout=20,
            user_agent="splent_feature_hubfile GitHub import",
            max_redirects=2,
        )
    except FetchError as error:
        current_app.logger.warning("GitHub import of %s refused: %s", url, error)
        if error.status == 404:
            return None, (jsonify({"message": not_found}), 404)
        return None, (jsonify({"message": str(error)}), 400)
    return body, None


@login_required
def upload_from_github():
    """Download a file from GitHub and stage it in the upload ``upload_id``"""
    current_app.logger.info("Entering /hubfile/upload-github")

    try:
        data = request.get_json()
        github_url = data.get("github_url", "").strip()
        branch = data.get("branch", "main").strip()
        file_path = data.get("file_path", "").strip()

        current_app.logger.info(
            f"github_url={github_url}, branch={branch}, file_path={file_path}"
        )

        # Validar parámetros
        if not github_url:
            current_app.logger.warning("GitHub URL is missing")
            return jsonify({"message": "GitHub URL is required"}), 400

        if not file_path:
            current_app.logger.warning("File path is missing")
            return jsonify({"message": "File path is required"}), 400

        # Validar que sea GitHub
        if "github.com" not in github_url.lower():
            current_app.logger.warning(f"Invalid GitHub URL: {github_url}")
            return jsonify(
                {"message": "Invalid GitHub URL. Must be from github.com"}
            ), 400

        # A file the hub does not take is refused before it is downloaded.
        filename = file_path.split("/")[-1]
        if artifacts.type_for(filename) is None:
            current_app.logger.warning(f"Not a file the hub takes: {filename}")
            return jsonify({"message": f"{filename} is not a file this hub takes"}), 400

        # Limpiar URL (remover .git, https://, github.com/, etc)
        github_url = github_url.rstrip("/").replace(".git", "")
        if github_url.startswith("https://"):
            github_url = github_url[8:]
        elif github_url.startswith("http://"):
            github_url = github_url[7:]

        # Remove github.com/ prefix
        if github_url.startswith("github.com/"):
            github_url = github_url[11:]

        # Construir URL raw de GitHub
        # Formato: https://raw.githubusercontent.com/owner/repo/branch/path/file
        raw_url = f"https://raw.githubusercontent.com/{github_url}/{branch}/{file_path}"
        current_app.logger.info(f"Downloading from: {raw_url}")

        kind = artifacts.type_for(filename)
        content, refused = _from_github(
            raw_url,
            kind.max_bytes() or GITHUB_FILE_MAX_BYTES,
            "File not found on GitHub. Check repository, branch, and path",
        )
        if refused:
            return refused

        # Staged as a dropped file is: checked as its type asks, within the
        # size its type takes.
        part = data.get("uuid") or uuid_module.uuid4().hex
        try:
            upload = upload_service.open(current_user, data.get("upload_id"))
            staged = upload_service.stage_bytes(upload, part, filename, bytes(content))
            db.session.commit()
        except UploadError as error:
            return _refused(error)

        current_app.logger.info(f"File {filename} staged from GitHub")
        return _staged_answer(
            upload, part, staged, f"{filename} uploaded successfully from GitHub"
        )

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Unexpected error in upload_from_github")
        return jsonify({"message": "The file could not be imported from GitHub."}), 500


@login_required
def list_github_files():
    """List the files of a GitHub folder the hub takes"""
    current_app.logger.info("Entering /hubfile/list-github-files")

    try:
        data = request.get_json()
        github_url = data.get("github_url", "").strip()
        branch = data.get("branch", "main").strip()
        folder_path = data.get("folder_path", "").strip()

        current_app.logger.info(
            f"github_url={github_url}, branch={branch}, folder_path={folder_path}"
        )

        # Validar parámetros
        if not github_url:
            return jsonify({"message": "GitHub URL is required"}), 400

        if not folder_path:
            return jsonify({"message": "Folder path is required"}), 400

        # Validar que sea GitHub
        if "github.com" not in github_url.lower():
            return jsonify(
                {"message": "Invalid GitHub URL. Must be from github.com"}
            ), 400

        # Limpiar URL
        github_url = github_url.rstrip("/").replace(".git", "")
        if github_url.startswith("https://"):
            github_url = github_url[8:]
        elif github_url.startswith("http://"):
            github_url = github_url[7:]

        if github_url.startswith("github.com/"):
            github_url = github_url[11:]

        # Normalizar folder path (remover .git, etc)
        folder_path = folder_path.rstrip("/")

        # Usar GitHub API para listar archivos
        # Formato: https://api.github.com/repos/owner/repo/contents/folder
        api_url = f"https://api.github.com/repos/{github_url}/contents/{folder_path}"

        current_app.logger.info(f"Fetching from API: {api_url}")

        body, refused = _from_github(
            f"{api_url}?{urlencode({'ref': branch})}",
            GITHUB_LISTING_MAX_BYTES,
            "Folder not found on GitHub",
        )
        if refused:
            return refused
        try:
            contents = json.loads(body)
        except ValueError:
            return jsonify(
                {"message": "GitHub did not answer with a folder listing"}
            ), 400

        # Si no es una lista, significa que es un archivo único
        if not isinstance(contents, list):
            return jsonify({"message": "Path is not a folder"}), 400

        # Only the files of the types the hub takes (artifacts.py).
        taken_files = [
            item["name"]
            for item in contents
            if item["type"] == "file" and artifacts.type_for(item["name"]) is not None
        ]

        if not taken_files:
            return jsonify({"message": "No files this hub takes in this folder"}), 404

        current_app.logger.info(f"Found {len(taken_files)} files")

        return jsonify({"files": taken_files}), 200

    except Exception:
        current_app.logger.exception("Unexpected error in list_github_files")
        return jsonify({"message": "The folder could not be read from GitHub."}), 500


GITHUB_ROUTES = (
    ("/hubfile/upload-github", upload_from_github),
    ("/hubfile/list-github-files", list_github_files),
)


def serve_github_import(state) -> None:
    """GITHUB_ROUTES, when the app that registers hubfile_bp imports from
    GitHub (``state`` is Flask's BlueprintSetupState)."""
    if not imports_from_github(state.app.config):
        return
    for rule, view in GITHUB_ROUTES:
        state.add_url_rule(rule, view_func=view, methods=["POST"])


hubfile_bp.record(serve_github_import)


@hubfile_bp.route("/hubfile/delete", methods=["POST"])
@login_required
def delete():
    """Take the part ``part`` (the zone's file) out of the upload ``upload_id``."""
    data = request.get_json(silent=True) or {}
    part = data.get("part") or data.get("filename")

    if not part:
        return jsonify({"message": "Filename is missing"}), 400

    try:
        upload = upload_service.owned(current_user, data.get("upload_id"))
        removed = upload_service.remove_part(upload, part)
        if not removed:
            db.session.rollback()
            return jsonify({"message": "File not found"}), 404
        db.session.commit()
    except UploadError as error:
        return _refused(error)
    return jsonify({"message": "File deleted successfully"}), 200


@hubfile_bp.route("/hubfiles/download/<int:file_id>", methods=["GET"])
def download_file(file_id):
    hubfile = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(hubfile)
    if not StorageService().exists(hubfile):
        abort(404, description="File missing in storage")

    user_cookie = hubfile_download_record_service.create_cookie(hubfile=hubfile)

    resp = make_response(StorageService().send(hubfile, as_attachment=True))
    resp.set_cookie("file_download_cookie", user_cookie)

    return resp


@hubfile_bp.route("/hubfile/clear_temp", methods=["POST"])
@login_required
def clear_temp():
    """Empty the upload ``upload_id``: "Clear all" in the zone."""
    data = request.get_json(silent=True) or {}
    try:
        upload = upload_service.owned(current_user, data.get("upload_id"))
        upload_service.discard(upload)
        db.session.commit()
    except UploadError as error:
        return _refused(error)
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": f"Error clearing the upload: {str(e)}"}), 500
    return jsonify({"message": "Upload cleared"}), 200


@hubfile_bp.route("/datasets/unsynchronized/<int:dataset_id>/files/<int:file_id>")
@login_required
def view_unsynchronized_file(dataset_id, file_id):
    # Look up dataset and file in the database.
    dataset = dataset_service.get_by_id(dataset_id)
    selected_file = hubfile_service.get_by_id(file_id)

    if not dataset or not selected_file or selected_file.dataset_id != dataset.id:
        abort(404)
    dataset_access.readable_or_404(dataset)

    user_cookie = hubfile_view_record_service.create_cookie(hubfile=selected_file)
    resp = make_response(_render_dataset_with_file(dataset, selected_file))
    resp.set_cookie("file_view_cookie", user_cookie)
    return resp


# The name of the endpoint up to 0.9.0, for url_for: it goes in the next minor.
@hubfile_bp.route(
    "/doi/<path:doi>/files/<string:filename>",
    methods=["GET"],
    endpoint="view_uvl_with_doi",
)
@hubfile_bp.route("/doi/<path:doi>/files/<string:filename>", methods=["GET"])
def view_file_by_doi(doi, filename):
    # 1. Check whether the DOI has been redirected to another one.
    new_doi = doi_mapping_service.get_new_doi(doi)
    if new_doi:
        return redirect(
            url_for("hubfile.view_file_by_doi", doi=new_doi, filename=filename),
            code=302,
        )

    # 2. Look up the dataset by DOI: 404 for metadata a deletion left behind,
    # 410 (or 451) for a withdrawn dataset (DL-2).
    dataset = dataset_access.by_doi_or_abort(doi)

    # 3. The file, by name within the dataset.
    return _file_page(
        dataset,
        filename,
        lambda name: url_for("hubfile.view_file_by_doi", doi=doi, filename=name),
    )


@hubfile_bp.route(
    "/records/<string:public_id>/files/<string:filename>", methods=["GET"]
)
def view_file_by_record(public_id, filename):
    """A file of a published dataset under its canonical landing (CO-5),
    /records/<public_id>/: the public page of a file of a dataset without a
    DOI (local_publication's), and another address of one with."""
    dataset = _published_or_abort(public_id)
    return _file_page(
        dataset,
        filename,
        lambda name: url_for(
            "hubfile.view_file_by_record", public_id=public_id, filename=name
        ),
    )


def _published_or_abort(public_id):
    """The dataset whose landing is /records/<public_id>/, as dataset
    answers it there: a draft has none (404), a withdrawn one answers 410,
    or 451 for a legal reason (DL-2), and whoever may not read it a 404."""
    dataset = dataset_service.find_by_public_id(public_id)
    if dataset is None or not dataset.is_synchronized():
        abort(404)
    if dataset.is_withdrawn():
        abort(451 if dataset.is_legally_withdrawn() else 410)
    return dataset_access.readable_or_404(dataset)


def _file_page(dataset, filename, address):
    """The dataset page with its file ``filename`` open, found by its name
    or by its path in the dataset; a name it had before it was renamed
    leads to the one it has, at ``address(name)`` (DM-10)."""
    selected_file = next(
        (hf for hf in dataset.files() if filename in (hf.name, hf.relative_path)),
        None,
    )
    if not selected_file:
        renamed = hubfile_service.renamed_from(dataset.id, filename)
        if renamed is None:
            abort(404)
        return redirect(address(renamed.name), code=RENAMED)

    user_cookie = hubfile_view_record_service.create_cookie(hubfile=selected_file)
    resp = make_response(_render_dataset_with_file(dataset, selected_file))
    resp.set_cookie("file_view_cookie", user_cookie)
    return resp


# The name of the endpoint up to 0.9.0, for url_for and for the features that
# look it up (generator's seed picker): it goes in the next minor.
@hubfile_bp.route(
    "/hubfiles/raw/<int:file_id>/<path:filename>",
    methods=["GET"],
    endpoint="raw_uvl",
)
@hubfile_bp.route("/hubfiles/raw/<int:file_id>/<path:filename>", methods=["GET"])
def raw_file(file_id, filename):
    # A public file is open to every site (raw_headers), which is what lets
    # tools on other sites (the FactLabel web app, flamapyIDE) fetch this
    # endpoint cross-origin — same behaviour as GitHub's raw URLs.
    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)
    _open_if_public(selected_file.dataset)

    # Security: check that the name matches. A name the file had before it
    # was renamed leads to the one it has (DM-10).
    if filename != selected_file.name:
        if hubfile_service.was_named(selected_file, filename):
            return redirect(
                url_for(
                    "hubfile.raw_file", file_id=file_id, filename=selected_file.name
                ),
                code=RENAMED,
            )
        return jsonify({"error": "Filename mismatch"}), 400
    if not StorageService().exists(selected_file):
        abort(404, description="File missing in storage")

    return _send_raw(selected_file)


def _abort_unless_readable(hubfile):
    """A file is read by whoever may read its dataset (dataset's access
    policy, DS-2), and is not there (404) for anyone else: the 403 this
    answered told a stranger the draft existed."""
    dataset_access.readable_or_404(hubfile.dataset)


@hubfile_bp.route("/hubfiles/<int:file_id>/workbench-content", methods=["GET"])
def workbench_content(file_id):
    """Return the text of a file (and what the domain features add) for the
    workbench.

    Read by whoever may read the dataset (dataset's access policy), a 404
    for anyone else, as the HTML routes.
    """
    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)

    repaired = False
    try:
        content, repaired = StorageService().read_readable_text(selected_file)
    except Exception:
        current_app.logger.exception("The text of file %s could not be read", file_id)
        content = _("The file could not be read.")

    user_cookie = hubfile_view_record_service.create_cookie(hubfile=selected_file)
    payload = {
        "id": selected_file.id,
        "name": selected_file.name,
        "size_bytes": selected_file.size,
        "size_human": selected_file.get_formatted_size(),
        "content": content,
        "download_url": url_for("hubfile.download_file", file_id=selected_file.id),
        "raw_url": url_for(
            "hubfile.raw_file", file_id=selected_file.id, filename=selected_file.name
        ),
        "view_url": selected_file.get_url(),
        # A model repaired after it was published shows its repaired copy,
        # saying so; the download is still the file as published.
        "repaired_notice": _(
            "This copy was repaired after it was published so that today's tools "
            "can read it. Download gives the file as published."
        )
        if repaired
        else None,
    }
    # The domain features add what they know about the file (uvl the IDE
    # link, factlabel its label) without the hub importing them.
    for hook in get_template_hooks("hubfile.workbench.content"):
        payload.update(hook(selected_file) or {})
    resp = make_response(jsonify(payload))
    resp.set_cookie("file_view_cookie", user_cookie)
    return resp


@hubfile_bp.route("/doi/<path:doi>/files/raw/<path:filename>", methods=["GET"])
@hubfile_bp.route("/doi/<path:doi>/files/raw/<path:filename>/", methods=["GET"])
def doi_file_raw(doi, filename):
    """A file of a published dataset by DOI and name (a dataset address,
    here because it serves a hubfile)."""
    new_doi = doi_mapping_service.get_new_doi(doi)
    if new_doi:
        # Where a published DOI went is public: another site follows it.
        g.raw_is_public = True
        return redirect(
            url_for("hubfile.doi_file_raw", doi=new_doi, filename=filename),
            code=302,
        )

    # 404 for metadata a deletion left behind, 410 (or 451) for a withdrawn
    # dataset (DL-2).
    dataset = dataset_access.by_doi_or_abort(doi)
    return _raw_of(
        dataset,
        filename,
        lambda path: url_for("hubfile.doi_file_raw", doi=doi, filename=path),
    )


@hubfile_bp.route(
    "/records/<string:public_id>/files/raw/<path:filename>", methods=["GET"]
)
def record_file_raw(public_id, filename):
    """A file of a published dataset by its path under the dataset's
    canonical landing (CO-5): the raw address of a file of a dataset
    without a DOI, as /doi/<doi>/files/raw/<name> is of one with."""
    dataset = _published_or_abort(public_id)
    return _raw_of(
        dataset,
        filename,
        lambda path: url_for(
            "hubfile.record_file_raw", public_id=public_id, filename=path
        ),
    )


def _raw_of(dataset, filename, address):
    """The content of the file of ``dataset`` at the path ``filename``, or at
    its name; a path it had before it was renamed leads to the one it has,
    at ``address(path)`` (DM-10)."""
    _open_if_public(dataset)
    selected_file = next(
        (hf for hf in dataset.files() if filename in (hf.relative_path, hf.name)),
        None,
    )
    if not selected_file:
        renamed = hubfile_service.renamed_from(dataset.id, filename)
        if renamed is None:
            abort(404, description="File not found in this dataset")
        return redirect(address(renamed.relative_path), code=RENAMED)

    if not StorageService().exists(selected_file):
        abort(404, description="File missing on disk")

    return _send_raw(selected_file)


# ── What a raw address answers ───────────────────────────────────────────────
#
# A file as it is, on the hub's own origin, whatever its owner uploaded, so
# nothing it holds may run there: the types of RAW_TYPES go out as what they
# are, and any other file as text, never as HTML or SVG; the browser guesses
# no other type (nosniff), and a file it opens is sandboxed, with no script
# and an origin of its own (CSP sandbox). A public file of a published
# dataset is open to every site, without credentials (CORS *, D7); a draft's,
# which its owner alone reads, is not.


def raw_mimetype(name: str) -> str:
    """The type a raw address answers the file ``name`` as."""
    return RAW_TYPES.get(posixpath.splitext(name.lower())[1], "text/plain")


def _send_raw(hubfile):
    # Let send_file add the charset to text once — passing
    # "text/plain; charset=utf-8" as mimetype makes Flask append another
    # "; charset=utf-8", resulting in a duplicated parameter that some
    # CORS-capable fetchers (notably the FactLabel web app) choke on, and
    # which the DOI route of version 2.12 answered.
    return StorageService().send(
        hubfile, mimetype=raw_mimetype(hubfile.name), as_attachment=False
    )


def _open_if_public(dataset):
    """Open the answer to every site when anyone may read ``dataset``."""
    g.raw_is_public = dataset_access.is_public(dataset)


@hubfile_bp.after_request
def raw_headers(response):
    """The headers of every answer of a raw address: its file's, a redirect
    to where it went, or an error. A preflight is open to every site, since
    the answer it asks about says whether its file is."""
    if request.endpoint not in RAW_ENDPOINTS:
        return response
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "sandbox"
    if request.method == "OPTIONS":
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
        asked = request.headers.get("Access-Control-Request-Headers")
        if asked:
            response.headers["Access-Control-Allow-Headers"] = asked
    elif g.get("raw_is_public"):
        response.headers["Access-Control-Allow-Origin"] = "*"
    return response
