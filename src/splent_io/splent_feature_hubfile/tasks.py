"""Background work for the features that process files (flamapy, factlabel).

uvlhub sent this work to an RQ queue drained by a worker container. A SPLENT
product runs no worker by default, so the work runs in a thread of the web
process instead, with the app context it needs. HUBFILE_TASKS_MODE picks:

- "thread" (default): a daemon thread per task,
- "rq": the framework's TaskQueueManager, for a product that runs a worker,
- "sync": right away, in the caller (what the tests use).

Tasks are named by dotted path, as RQ wants them, e.g.
"splent_io.splent_feature_flamapy.tasks.transform_uvl".

A task that reads the database (factlabel reads the new hubfile) passes
after_commit=True: hubfile-created is sent while the row is being flushed,
before it is committed, so the task waits for the commit and is dropped on a
rollback. Run "sync", it gets an app context of its own, hence a session of
its own: the committing one cannot run SQL any more.
"""

import importlib
import logging
import threading

from flask import current_app
from sqlalchemy import event
from sqlalchemy.orm import Session
from splent_framework.db import db

PENDING_KEY = "hubfile_pending_tasks"

logger = logging.getLogger(__name__)


def _resolve(task_name: str):
    module_name, _, func_name = task_name.rpartition(".")
    return getattr(importlib.import_module(module_name), func_name)


def _run_in_app(app, task_name: str, kwargs: dict):
    with app.app_context():
        try:
            _resolve(task_name)(**kwargs)
        except Exception:  # a failed task must not take the process down
            logger.exception("Background task %s failed", task_name)


def _dispatch(app, task_name: str, timeout, kwargs: dict, own_context: bool):
    mode = app.config.get("HUBFILE_TASKS_MODE") or (
        "sync" if app.config.get("TESTING") else "thread"
    )

    if mode == "sync":
        if own_context:
            with app.app_context():
                return _resolve(task_name)(**kwargs)
        return _resolve(task_name)(**kwargs)

    if mode == "rq":
        from splent_framework.managers.task_queue_manager import TaskQueueManager

        return TaskQueueManager().enqueue_task(task_name, timeout=timeout, **kwargs)

    thread = threading.Thread(
        target=_run_in_app, args=(app, task_name, kwargs), daemon=True
    )
    thread.start()
    return thread


def run_task(task_name: str, timeout: int | None = None, after_commit=False, **kwargs):
    """Run ``task_name(**kwargs)`` in the background (see the module doc)."""
    app = current_app._get_current_object()
    if not after_commit:
        return _dispatch(app, task_name, timeout, kwargs, own_context=False)

    db.session.info.setdefault(PENDING_KEY, []).append(
        (app, task_name, timeout, kwargs)
    )
    return None


@event.listens_for(Session, "after_commit")
def _run_tasks_after_commit(session):
    for app, task_name, timeout, kwargs in session.info.pop(PENDING_KEY, []):
        try:
            _dispatch(app, task_name, timeout, kwargs, own_context=True)
        except Exception:  # the commit already happened: report, do not undo
            logger.exception("Background task %s failed", task_name)


@event.listens_for(Session, "after_soft_rollback")
def _drop_tasks_after_rollback(session, previous_transaction):
    # Only when the outermost transaction is undone, not a savepoint inside it.
    if previous_transaction.parent is None:
        session.info.pop(PENDING_KEY, None)
