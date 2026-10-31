"""Background work for the features that process files (uvl, factlabel).

They name their tasks by dotted path, as RQ wanted them, e.g.
"splent_io.splent_feature_uvl.tasks.transform_hubfile", and run_task hands
each one to the framework's tasks (splent_framework.tasks): a bounded pool
of threads in the web process, or a worker, as TASKS_MODE says, and the
caller itself in the tests. A file processed twice in a row before its
first run starts is processed once (the run's key is the hubfile).

HUBFILE_TASKS_MODE = "sync" runs a task right away in the caller, whatever
TASKS_MODE says. Seeders and commands set it while they build data that has
to be complete when they end. Any other value leaves it to TASKS_MODE.

A task that reads the database (factlabel reads the new hubfile) passes
after_commit=True: hubfile-created is sent while the row is being flushed,
before it is committed, so the task waits for the commit and is dropped on a
rollback. Run "sync", it gets an app context of its own, hence a session of
its own: the committing one cannot run SQL any more.
"""

import importlib
import logging

from flask import current_app
from sqlalchemy import event
from sqlalchemy.orm import Session
from splent_framework.db import db

PENDING_KEY = "hubfile_pending_tasks"

logger = logging.getLogger(__name__)


def _resolve(task_name: str):
    module_name, _, func_name = task_name.rpartition(".")
    return getattr(importlib.import_module(module_name), func_name)


def _run_now(app, task_name: str, kwargs: dict, own_context: bool):
    if own_context:
        with app.app_context():
            return _resolve(task_name)(**kwargs)
    return _resolve(task_name)(**kwargs)


def run_task(task_name: str, timeout: int | None = None, after_commit=False, **kwargs):
    """Run ``task_name(**kwargs)`` in the background (see the module doc).
    Answers the framework's run, or the task's result when run "sync"."""
    app = current_app._get_current_object()
    if app.config.get("HUBFILE_TASKS_MODE") == "sync":
        if not after_commit:
            return _run_now(app, task_name, kwargs, own_context=False)
        db.session.info.setdefault(PENDING_KEY, []).append((app, task_name, kwargs))
        return None

    from splent_framework.tasks import enqueue

    key = kwargs.get("hubfile_id")
    return enqueue(
        task_name,
        kwargs,
        key=None if key is None else f"hubfile-{key}",
        after_commit=bool(after_commit),
        timeout=timeout,
    )


@event.listens_for(Session, "after_commit")
def _run_tasks_after_commit(session):
    for app, task_name, kwargs in session.info.pop(PENDING_KEY, []):
        try:
            _run_now(app, task_name, kwargs, own_context=True)
        except Exception:  # the commit already happened: report, do not undo
            logger.exception("Background task %s failed", task_name)


@event.listens_for(Session, "after_rollback")
def _drop_tasks_after_rollback(session):
    session.info.pop(PENDING_KEY, None)
