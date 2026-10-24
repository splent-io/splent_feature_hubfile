"""
hubfile feature configuration.

HUBFILE_TASKS_MODE: how the file processing of the domain features runs
(see tasks.py): "thread" (default when empty), "rq" or "sync".

HUBFILE_MAX_UNZIPPED_BYTES, HUBFILE_MAX_FILES and HUBFILE_MAX_ZIP_RATIO:
how much an uploaded ZIP may unpack to (see UploadIngestService).
"""

import os

DEFAULT_MAX_UNZIPPED_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_FILES = 20000
DEFAULT_MAX_ZIP_RATIO = 200


def _int(value, default: int) -> int:
    try:
        return int(value or default)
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
        }
    )
