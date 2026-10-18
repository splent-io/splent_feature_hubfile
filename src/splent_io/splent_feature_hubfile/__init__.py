from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_hubfile.services import (
    HubfileDownloadRecordService,
    HubfileService,
    HubfileViewRecordService,
    UploadIngestService,
)

hubfile_bp = create_blueprint(__name__)


def init_feature(app):
    from flask_cors import CORS

    from splent_io.splent_feature_hubfile.config import inject_config

    inject_config(app)

    register_service(app, "HubfileService", HubfileService)
    register_service(app, "HubfileViewRecordService", HubfileViewRecordService)
    register_service(app, "HubfileDownloadRecordService", HubfileDownloadRecordService)
    register_service(app, "UploadIngestService", UploadIngestService)

    # The raw text of a file is readable from any site, like GitHub's raw
    # URLs: FactLabel and the Flamapy IDE fetch it from their own origins.
    # uvlhub set this in its app factory.
    CORS(app, resources={r"/hubfiles/raw/*": {"origins": "*"}})


def inject_context_vars(app):
    return {}
