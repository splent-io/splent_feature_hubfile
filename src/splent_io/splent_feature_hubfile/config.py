"""
hubfile feature configuration.

HUBFILE_TASKS_MODE: how the file processing of the domain features runs
(see tasks.py): "thread" (default when empty), "rq" or "sync".
"""

import os


def inject_config(app):
    app.config.update(
        {
            "HUBFILE_TASKS_MODE": os.getenv("HUBFILE_TASKS_MODE", ""),
        }
    )
