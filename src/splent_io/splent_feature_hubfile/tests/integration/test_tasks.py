"""run_task: the background work of the domain features in its three modes."""

import sys
import types
from unittest.mock import MagicMock, patch

from splent_io.splent_feature_hubfile import tasks

CALLS = []


def record(**kwargs):
    from flask import current_app

    CALLS.append((current_app.name, kwargs))


TASK = __name__ + ".record"


def test_sync_runs_in_place(test_app):
    CALLS.clear()
    with test_app.app_context():
        test_app.config["HUBFILE_TASKS_MODE"] = "sync"
        tasks.run_task(TASK, x=1)
    assert CALLS == [(test_app.name, {"x": 1})]


def test_thread_runs_with_the_app_context(test_app):
    CALLS.clear()
    with test_app.app_context():
        test_app.config["HUBFILE_TASKS_MODE"] = "thread"
        try:
            thread = tasks.run_task(TASK, x=2)
        finally:
            test_app.config["HUBFILE_TASKS_MODE"] = ""
    thread.join(timeout=5)
    assert CALLS == [(test_app.name, {"x": 2})]


def test_a_failing_thread_task_does_not_raise(test_app):
    with test_app.app_context():
        test_app.config["HUBFILE_TASKS_MODE"] = "thread"
        try:
            thread = tasks.run_task("builtins.int", base="nope")
        finally:
            test_app.config["HUBFILE_TASKS_MODE"] = ""
    thread.join(timeout=5)  # logged, not raised


def test_rq_enqueues_on_the_framework_queue(test_app):
    # The framework's queue imports rq, which a product only installs when it
    # runs a worker; a stand-in module keeps the test independent of it.
    manager = MagicMock()
    fake = types.ModuleType("splent_framework.managers.task_queue_manager")
    fake.TaskQueueManager = manager
    with test_app.app_context(), patch.dict(sys.modules, {fake.__name__: fake}):
        test_app.config["HUBFILE_TASKS_MODE"] = "rq"
        try:
            tasks.run_task(TASK, timeout=7, x=3)
        finally:
            test_app.config["HUBFILE_TASKS_MODE"] = ""
    manager.return_value.enqueue_task.assert_called_once_with(TASK, timeout=7, x=3)


def test_testing_defaults_to_sync(test_app):
    CALLS.clear()
    with test_app.app_context():
        assert test_app.config.get("TESTING")
        tasks.run_task(TASK, x=4)
    assert CALLS == [(test_app.name, {"x": 4})]


def test_after_commit_waits_for_the_commit(clean_database, test_app, make_user):
    from splent_framework.db import db

    CALLS.clear()
    test_app.config["HUBFILE_TASKS_MODE"] = "sync"
    try:
        tasks.run_task(TASK, after_commit=True, x=5)
        assert CALLS == []
        make_user()  # commits
    finally:
        test_app.config["HUBFILE_TASKS_MODE"] = ""
    assert CALLS == [(test_app.name, {"x": 5})]
    db.session.commit()  # nothing left to run
    assert len(CALLS) == 1


def test_after_commit_tasks_are_dropped_on_rollback(clean_database, test_app):
    from splent_framework.db import db

    from splent_io.splent_feature_auth.models import User

    CALLS.clear()
    # As in practice: asked for inside a transaction (hubfile-created fires
    # during the flush of the new row), which is then rolled back.
    db.session.add(User(email="x@example.com", password="secret-123456"))
    db.session.flush()
    tasks.run_task(TASK, after_commit=True, x=6)
    db.session.rollback()
    db.session.commit()
    assert CALLS == []
