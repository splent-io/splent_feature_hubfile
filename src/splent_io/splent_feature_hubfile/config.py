"""
hubfile feature configuration.

HUBFILE_TASKS_MODE: "sync" processes the files of the domain features right
away, in the caller; any other value leaves it to the framework's TASKS_MODE
(see tasks.py).

HUBFILE_STORAGE_ROOT and HUBFILE_STORAGE_BACKEND: where the files are kept
(storage.py). HUBFILE_UPLOAD_EXPIRY_HOURS: how long an upload under way and
the other temporaries last (uploads.py).

HUBFILE_FILE_EXTENSIONS and HUBFILE_FILE_MAX_SIZE: the generic file type,
any file (artifacts.py). HUBFILE_UNPACK_ARCHIVES: whether an uploaded ZIP is
unpacked into its files, or kept as a file. HUBFILE_ZIP_MAX_SIZE: how big an
uploaded ZIP may be, and HUBFILE_MAX_UNZIPPED_BYTES, HUBFILE_MAX_FILES and
HUBFILE_MAX_ZIP_RATIO how much it may unpack to (see UploadIngestService).
HUBFILE_GITHUB_IMPORT: whether the upload zone imports files from GitHub,
with its routes (routes.py).

[tool.splent.config_schema] in pyproject.toml declares each one's type. A
framework that reads it (1.22.0 and later) resolves them itself right after
inject_config, so a value of the wrong type stops the start there instead
of keeping the default below. An older one leaves them to this module.
"""

import os

from splent_io.splent_feature_hubfile.artifacts import (
    normalize_extensions,
    size_in_bytes,
)

DEFAULT_MAX_UNZIPPED_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_FILES = 20000
DEFAULT_MAX_ZIP_RATIO = 200
DEFAULT_UPLOAD_EXPIRY_HOURS = 24
DEFAULT_FILE_MAX_SIZE = 20 * 1024 * 1024
DEFAULT_ZIP_MAX_SIZE = 100 * 1024 * 1024


def _int(value, default: int) -> int:
    try:
        return int(value or default)
    except ValueError:
        return default


def _flag(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _size(raw: str, default: int) -> int | None:
    """Bytes from 100M, 1G or 524288, 0 for no limit. A typo keeps the
    default, as before the schema."""
    if not raw.strip():
        return default
    try:
        return size_in_bytes(raw.strip())
    except ValueError:
        return default


def zip_limits(config=None) -> dict:
    """The three limits of a ZIP upload: from ``config`` (app.config) when
    given, else from the environment, else the defaults."""
    if config is not None:
        source = config.get
    else:
        source = os.getenv
    return {
        "max_bytes": _int(
            source("HUBFILE_MAX_UNZIPPED_BYTES"), DEFAULT_MAX_UNZIPPED_BYTES
        ),
        "max_files": _int(source("HUBFILE_MAX_FILES"), DEFAULT_MAX_FILES),
        "max_ratio": _int(source("HUBFILE_MAX_ZIP_RATIO"), DEFAULT_MAX_ZIP_RATIO),
    }


def inject_config(app):
    app.config.update(
        {
            "HUBFILE_TASKS_MODE": os.getenv("HUBFILE_TASKS_MODE", ""),
            # Where the files are kept. Empty is the "hubfile" folder of the
            # protected uploads, the folder hubfile 0.4 wrote to, which
            # production mounts as a volume.
            "HUBFILE_STORAGE_ROOT": os.getenv("HUBFILE_STORAGE_ROOT", ""),
            "HUBFILE_STORAGE_BACKEND": os.getenv("HUBFILE_STORAGE_BACKEND", "")
            or "local",
            # How long an upload under way keeps its files after the last one
            # came, and how old a temporary may get, before they are swept.
            "HUBFILE_UPLOAD_EXPIRY_HOURS": _int(
                os.getenv("HUBFILE_UPLOAD_EXPIRY_HOURS"), DEFAULT_UPLOAD_EXPIRY_HOURS
            ),
            # The generic type: the extensions it takes (["*"] for any) and
            # the largest file of it. Empty takes nothing.
            "HUBFILE_FILE_EXTENSIONS": normalize_extensions(
                os.getenv("HUBFILE_FILE_EXTENSIONS", "")
            ),
            "HUBFILE_FILE_MAX_SIZE": _size(
                os.getenv("HUBFILE_FILE_MAX_SIZE", ""), DEFAULT_FILE_MAX_SIZE
            ),
            # Whether a ZIP that comes in is unpacked into its files. A hub
            # that keeps ZIPs as files has a type that takes them.
            "HUBFILE_UNPACK_ARCHIVES": _flag(
                os.getenv("HUBFILE_UNPACK_ARCHIVES", "true")
            ),
            # The largest ZIP an upload takes, before it unpacks.
            "HUBFILE_ZIP_MAX_SIZE": _size(
                os.getenv("HUBFILE_ZIP_MAX_SIZE", ""), DEFAULT_ZIP_MAX_SIZE
            ),
            # The most bytes the ZIPs of one upload may unpack to, counted as
            # they unpack, whatever their headers claim (HF-2).
            "HUBFILE_MAX_UNZIPPED_BYTES": _int(
                os.getenv("HUBFILE_MAX_UNZIPPED_BYTES"), DEFAULT_MAX_UNZIPPED_BYTES
            ),
            # The most files they may hold.
            "HUBFILE_MAX_FILES": _int(
                os.getenv("HUBFILE_MAX_FILES"), DEFAULT_MAX_FILES
            ),
            # The most a file of more than 1 MiB may grow from its compressed
            # size: a ZIP bomb grows by a thousand times or more.
            "HUBFILE_MAX_ZIP_RATIO": _int(
                os.getenv("HUBFILE_MAX_ZIP_RATIO"), DEFAULT_MAX_ZIP_RATIO
            ),
            # Whether the upload zone imports from GitHub, and its routes
            # are served.
            "HUBFILE_GITHUB_IMPORT": _flag(os.getenv("HUBFILE_GITHUB_IMPORT", "true")),
        }
    )
