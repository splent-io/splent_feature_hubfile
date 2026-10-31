"""run_task: the background work of the domain features, on the framework's
tasks, or right away with HUBFILE_TASKS_MODE = "sync"."""

from unittest.mock import patch

from splent_framework.tasks import TaskRun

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
        try:
            tasks.run_task(TASK, x=1)
        finally:
            test_app.config["HUBFILE_TASKS_MODE"] = ""
    assert CALLS == [(test_app.name, {"x": 1})]


def test_otherwise_the_framework_runs_it(test_app):
    """The tests run the framework's tasks in the caller (TASKS_MODE is sync
    there); a product runs them in its bounded pool or its worker."""
    CALLS.clear()
    with test_app.app_context():
        run = tasks.run_task(TASK, x=2)
    assert isinstance(run, TaskRun)
    assert CALLS == [(test_app.name, {"x": 2})]


def test_the_framework_gets_the_timeout_and_one_run_per_file(test_app):
    with test_app.app_context(), patch("splent_framework.tasks.enqueue") as enqueue:
        tasks.run_task(TASK, timeout=7, hubfile_id=3)
    enqueue.assert_called_once_with(
        TASK, {"hubfile_id": 3}, key="hubfile-3", after_commit=False, timeout=7
    )


def test_a_failing_task_does_not_raise(test_app):
    with test_app.app_context():
        tasks.run_task("builtins.int", base="nope")  # logged, not raised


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


def test_after_commit_on_the_framework_waits_too(clean_database, test_app, make_user):
    from splent_framework.db import db

    from splent_io.splent_feature_auth.models import User

    CALLS.clear()
    db.session.add(User(email="y@example.com", password="secret-123456"))
    db.session.flush()
    tasks.run_task(TASK, after_commit=True, x=7)
    assert CALLS == []
    db.session.commit()
    assert CALLS == [(test_app.name, {"x": 7})]


def test_after_commit_tasks_are_dropped_on_rollback(clean_database, test_app):
    from splent_framework.db import db

    from splent_io.splent_feature_auth.models import User

    CALLS.clear()
    # As in practice: asked for inside a transaction (hubfile-created fires
    # during the flush of the new row), which is then rolled back.
    for mode in ("sync", ""):
        test_app.config["HUBFILE_TASKS_MODE"] = mode
        try:
            db.session.add(User(email=f"x{mode}@example.com", password="secret-123456"))
            db.session.flush()
            tasks.run_task(TASK, after_commit=True, x=6)
            db.session.rollback()
            db.session.commit()
        finally:
            test_app.config["HUBFILE_TASKS_MODE"] = ""
    assert CALLS == []
