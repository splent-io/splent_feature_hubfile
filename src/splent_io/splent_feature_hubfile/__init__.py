from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.configuration.layers import from_environment
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_hubfile.services import (
    HubfileDownloadRecordService,
    HubfileService,
    HubfileViewRecordService,
    UploadIngestService,
)
from splent_io.splent_feature_hubfile.storage import StorageService
from splent_io.splent_feature_hubfile.uploads import UploadSessionService

hubfile_bp = create_blueprint(__name__)

# The routes that take a file in a request, whose cap is the largest file the
# hub takes rather than the app's (cap_the_uploads).
UPLOAD_ENDPOINTS = ("hubfile.upload_file",)


def init_feature(app):
    from splent_io.splent_feature_hubfile import artifacts

    # config.inject_config has run, and the framework has resolved the
    # parameters the schema declares over what it wrote: running it again
    # here would undo that.
    register_service(app, "HubfileService", HubfileService)
    register_service(app, "HubfileViewRecordService", HubfileViewRecordService)
    register_service(app, "HubfileDownloadRecordService", HubfileDownloadRecordService)
    register_service(app, "UploadIngestService", UploadIngestService)
    # dataset reaches the files and the uploads through these: it cannot
    # import this feature, which stands on it.
    register_service(app, "StorageService", StorageService)
    register_service(app, "UploadSessionService", UploadSessionService)

    # Any file, for a hub without a type of its own. It takes what
    # HUBFILE_FILE_EXTENSIONS names, nothing by default.
    artifacts.register_artifact_type(
        artifacts.GENERIC,
        "file",
        extensions="HUBFILE_FILE_EXTENSIONS",
        max_size="HUBFILE_FILE_MAX_SIZE",
        folder="files",
    )

    cap_the_uploads(app)

    # The files of the published datasets, for a search feature and explore
    # to browse (search_sources.py).
    from splent_io.splent_feature_hubfile.search_sources import (
        register as register_search_source,
    )

    register_search_source(app)

    # What dataset's forms call the files and which extensions their file
    # inputs take, from the types the hub takes: dataset cannot import this
    # feature, which stands on it.
    app.add_template_global(artifacts.files_noun, name="hubfile_files_noun")
    app.add_template_global(artifacts.accept, name="hubfile_accept")

    # The raw content of a public file is readable from any site, like
    # GitHub's raw URLs: FactLabel and the Flamapy IDE fetch it from their
    # own origins. routes.raw_headers says so on each answer; uvlhub opened
    # /hubfiles/raw/* in its app factory.


def cap_the_uploads(app):
    """The upload of a file takes as much as the largest file the hub takes
    (artifacts.upload_limits), a ZIP or a file of a type, and no other
    request does: the app's MAX_CONTENT_LENGTH stays the cap of the rest.

    Set on the request before anything reads its body, so before CSRF's
    check, which reads the form, and which the framework registers after
    the features. A body announced bigger than that is answered at once,
    with the JSON the zone shows on the file. A MAX_CONTENT_LENGTH the
    deployment's environment sets is the deployment's choice, and stays.
    """

    @app.before_request
    def _cap():
        from flask import request

        from splent_io.splent_feature_hubfile.routes import (
            too_large_answer,
            upload_request_limit,
        )

        if request.endpoint not in UPLOAD_ENDPOINTS:
            return None
        if from_environment("MAX_CONTENT_LENGTH"):
            return None
        limit = upload_request_limit()
        if limit is None:
            return None
        request.max_content_length = limit
        if request.content_length is not None and request.content_length > limit:
            return too_large_answer()
        return None


def inject_context_vars(app):
    return {}
