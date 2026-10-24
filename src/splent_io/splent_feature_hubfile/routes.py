import uuid as uuid_module
from io import BytesIO
from pathlib import Path

import requests
from flask import (
    abort,
    current_app,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user
from splent_framework.db import db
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
        uvl_content=None,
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


@hubfile_bp.route("/hubfile/upload-github", methods=["POST"])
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
        # Formato: https://raw.githubusercontent.com/owner/repo/branch/path/file.uvl
        raw_url = f"https://raw.githubusercontent.com/{github_url}/{branch}/{file_path}"
        current_app.logger.info(f"Downloading from: {raw_url}")

        # Descargar archivo
        try:
            response = requests.get(raw_url, timeout=10)
            response.raise_for_status()
        except requests.exceptions.Timeout:
            current_app.logger.warning("GitHub download timeout")
            return jsonify(
                {
                    "message": "GitHub download timeout. File is too large or connection is slow"
                }
            ), 408
        except requests.exceptions.HTTPError as e:
            current_app.logger.warning(f"GitHub HTTP error: {e.response.status_code}")
            if e.response.status_code == 404:
                return jsonify(
                    {
                        "message": "File not found on GitHub. Check repository, branch, and path"
                    }
                ), 404
            return jsonify({"message": f"GitHub error: {e.response.status_code}"}), 400
        except requests.exceptions.RequestException as e:
            current_app.logger.exception(f"Error downloading from GitHub: {e}")
            return jsonify({"message": f"Error downloading from GitHub: {str(e)}"}), 500

        # Staged as a dropped file is: checked as its type asks, within the
        # size its type takes.
        part = data.get("uuid") or uuid_module.uuid4().hex
        try:
            upload = upload_service.open(current_user, data.get("upload_id"))
            staged = upload_service.stage_bytes(
                upload, part, filename, response.content
            )
            db.session.commit()
        except UploadError as error:
            return _refused(error)

        current_app.logger.info(f"File {filename} staged from GitHub")
        return _staged_answer(
            upload, part, staged, f"{filename} uploaded successfully from GitHub"
        )

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Unexpected error in upload_from_github: {e}")
        return jsonify({"message": f"Unexpected error: {str(e)}"}), 500


@hubfile_bp.route("/hubfile/list-github-files", methods=["POST"])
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

        try:
            response = requests.get(api_url, params={"ref": branch}, timeout=10)
            response.raise_for_status()
        except requests.exceptions.Timeout:
            return jsonify({"message": "GitHub API timeout"}), 408
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return jsonify({"message": "Folder not found on GitHub"}), 404
            return jsonify(
                {"message": f"GitHub API error: {e.response.status_code}"}
            ), 400
        except requests.exceptions.RequestException as e:
            current_app.logger.exception(f"Error fetching from GitHub API: {e}")
            return jsonify(
                {"message": f"Error connecting to GitHub API: {str(e)}"}
            ), 500

        # Procesar respuesta
        contents = response.json()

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

    except Exception as e:
        current_app.logger.exception(f"Unexpected error in list_github_files: {e}")
        return jsonify({"message": f"Unexpected error: {str(e)}"}), 500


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


@hubfile_bp.route("/doi/<path:doi>/files/<string:filename>", methods=["GET"])
def view_uvl_with_doi(doi, filename):
    # 1. Check whether the DOI has been redirected to another one.
    new_doi = doi_mapping_service.get_new_doi(doi)
    if new_doi:
        return redirect(
            url_for("hubfile.view_uvl_with_doi", doi=new_doi, filename=filename),
            code=302,
        )

    # 2. Look up the dataset by DOI: 404 for metadata a deletion left behind,
    # 410 (or 451) for a withdrawn dataset (DL-2).
    dataset = dataset_access.by_doi_or_abort(doi)

    # 3. Find the hubfile by name within the dataset.
    selected_file = next(
        (hf for hf in dataset.files() if filename in (hf.name, hf.relative_path)),
        None,
    )
    if not selected_file:
        abort(404)

    user_cookie = hubfile_view_record_service.create_cookie(hubfile=selected_file)
    resp = make_response(_render_dataset_with_file(dataset, selected_file))
    resp.set_cookie("file_view_cookie", user_cookie)
    return resp


@hubfile_bp.route("/hubfiles/raw/<int:file_id>/<path:filename>", methods=["GET"])
def raw_uvl(file_id, filename):
    # CORS is opened for /hubfiles/raw/* in this feature's init_feature
    # ({"origins": "*"}), which is what lets fmfactlabel.github.io and
    # ide.flamapy.org fetch this endpoint cross-origin — same behaviour as
    # GitHub's raw URLs.
    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)

    # Security: check that the name matches.
    if filename != selected_file.name:
        return jsonify({"error": "Filename mismatch"}), 400
    if not StorageService().exists(selected_file):
        abort(404, description="File missing in storage")

    # Let send_file add the charset once — passing "text/plain; charset=utf-8"
    # as mimetype makes Flask append another "; charset=utf-8", resulting in
    # a duplicated parameter that some CORS-capable fetchers (notably the
    # FactLabel web app) choke on.
    return StorageService().send(
        selected_file, mimetype="text/plain", as_attachment=False
    )


def _abort_unless_readable(hubfile):
    """A file is read by whoever may read its dataset (dataset's access
    policy, DS-2), and is not there (404) for anyone else: the 403 this
    answered told a stranger the draft existed."""
    dataset_access.readable_or_404(hubfile.dataset)


@hubfile_bp.route("/hubfiles/<int:file_id>/workbench-content", methods=["GET"])
def workbench_content(file_id):
    """Return the UVL (and what the domain features add) for a single file.

    Read by whoever may read the dataset (dataset's access policy), a 404
    for anyone else, as the HTML routes.
    """
    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)

    try:
        uvl = StorageService().read_text(selected_file)
    except Exception as e:
        uvl = f"[Error reading file: {e}]"

    user_cookie = hubfile_view_record_service.create_cookie(hubfile=selected_file)
    payload = {
        "id": selected_file.id,
        "name": selected_file.name,
        "size_bytes": selected_file.size,
        "size_human": selected_file.get_formatted_size(),
        "uvl": uvl,
        "download_url": url_for("hubfile.download_file", file_id=selected_file.id),
        "raw_url": url_for(
            "hubfile.raw_uvl", file_id=selected_file.id, filename=selected_file.name
        ),
        "view_url": selected_file.get_url(),
    }
    # The domain features add what they know about the file (flamapy the IDE
    # link, factlabel its label) without the hub importing them.
    for hook in get_template_hooks("hubfile.workbench.content"):
        payload.update(hook(selected_file) or {})
    resp = make_response(jsonify(payload))
    resp.set_cookie("file_view_cookie", user_cookie)
    return resp


# uvlhighlight, José Miguel Horcas' LaTeX package for UVL (LPPL-1.3c), which
# the LaTeX ZIP carries so its .tex compiles. It ships with this feature,
# with its LICENSE.txt, and is copied into the ZIP whole.
UVLHIGHLIGHT_DIR = (
    Path(__file__).resolve().parent / "assets" / "vendor" / "uvlhighlight"
)


def _generate_latex_content(file_id, include_document=False):
    """Helper function to generate LaTeX content from UVL file."""
    selected_file = hubfile_service.get_or_404(file_id)

    try:
        uvl_content = StorageService().read_text(selected_file)
    except Exception as e:
        current_app.logger.error(f"Error reading UVL file {file_id}: {e}")
        return None

    latex_content = r"\usepackage{uvlhighlight}" + "\n\n"

    if include_document:
        latex_content += r"\begin{document}" + "\n\n"

    latex_content += r"\begin{lstlisting}[language=UVL]" + "\n"
    latex_content += uvl_content
    if not uvl_content.endswith("\n"):
        latex_content += "\n"
    latex_content += r"\end{lstlisting}" + "\n"

    if include_document:
        latex_content += "\n" + r"\end{document}" + "\n"

    return latex_content


@hubfile_bp.route("/hubfile/to_latex/<int:file_id>", methods=["GET"])
def to_latex_content(file_id):
    """Get LaTeX content as JSON (for displaying in modal)."""
    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)

    latex_content = _generate_latex_content(file_id, include_document=False)
    if latex_content is None:
        return jsonify({"error": "Could not read file"}), 500

    tex_filename = selected_file.name.replace(".uvl", ".tex")

    return jsonify({"content": latex_content, "filename": tex_filename}), 200


@hubfile_bp.route("/hubfile/to_latex_zip/<int:file_id>", methods=["GET"])
def to_latex_zip(file_id):
    """Export UVL to LaTeX + package files as ZIP."""
    import zipfile

    selected_file = hubfile_service.get_or_404(file_id)
    _abort_unless_readable(selected_file)
    include_document = request.args.get("include_document", "false").lower() == "true"
    latex_content = _generate_latex_content(file_id, include_document=include_document)
    if latex_content is None:
        return jsonify({"error": "Could not read file"}), 500
    # Without the package the .tex does not compile: say so rather than
    # hand over a ZIP that looks complete.
    if not (UVLHIGHLIGHT_DIR / "uvlhighlight.sty").is_file():
        current_app.logger.error("uvlhighlight is missing from %s", UVLHIGHLIGHT_DIR)
        return jsonify({"error": "The uvlhighlight package is missing"}), 500

    tex_filename = selected_file.name.replace(".uvl", ".tex")

    # Crear ZIP con el .tex + archivos del paquete
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        # Agregar el archivo .tex
        zip_file.writestr(tex_filename, latex_content)

        # The uvlhighlight package, under uvlhighlight/ in the ZIP
        for file in sorted(UVLHIGHLIGHT_DIR.rglob("*")):
            if file.is_file():
                arcname = file.relative_to(UVLHIGHLIGHT_DIR.parent)
                zip_file.writestr(arcname.as_posix(), file.read_bytes())

    zip_buffer.seek(0)
    zip_filename = selected_file.name.replace(".uvl", ".zip")

    return send_file(
        zip_buffer,
        as_attachment=True,
        download_name=zip_filename,
        mimetype="application/zip",
    )


@hubfile_bp.route("/doi/<path:doi>/files/raw/<path:filename>", methods=["GET"])
@hubfile_bp.route("/doi/<path:doi>/files/raw/<path:filename>/", methods=["GET"])
def doi_file_raw(doi, filename):
    """A file of a published dataset by DOI and name (uvlhub's dataset route,
    here because it serves a hubfile)."""
    new_doi = doi_mapping_service.get_new_doi(doi)
    if new_doi:
        return redirect(
            url_for("hubfile.doi_file_raw", doi=new_doi, filename=filename),
            code=302,
        )

    # 404 for metadata a deletion left behind, 410 (or 451) for a withdrawn
    # dataset (DL-2).
    dataset = dataset_access.by_doi_or_abort(doi)

    selected_file = next(
        (hf for hf in dataset.files() if filename in (hf.relative_path, hf.name)),
        None,
    )
    if not selected_file:
        abort(404, description="File not found in this DOI dataset")

    if not StorageService().exists(selected_file):
        abort(404, description="File missing on disk")

    # send_file adds the charset itself (see raw_uvl); uvlhub passed it here
    # too and answered "charset=utf-8; charset=utf-8".
    return StorageService().send(
        selected_file, mimetype="text/plain", as_attachment=False
    )
