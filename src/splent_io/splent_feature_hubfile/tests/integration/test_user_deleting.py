"""An account that goes: its records of files let go of it.

Every record of a visit to a file, or a download, pointed at the account,
and hubfile did not listen to auth's user-deleting, so the database refused
to delete an account that had ever opened or downloaded a file while signed
in, and the accounts screen answered with AccountInUseError. The records now
stay counted without the account, in the same transaction as its deletion.

The files of the account's drafts go with the drafts (dataset), and so do
the records of those files, whoever made them.
"""

import pytest
from splent_framework.db import db

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_auth.services import AuthenticationService
from splent_io.splent_feature_hubfile.models import (
    Hubfile,
    HubfileDownloadRecord,
    HubfileViewRecord,
)


def _record_both(hubfile, user_id):
    db.session.add_all(
        [
            HubfileViewRecord(user_id=user_id, file_id=hubfile.id, view_cookie="v"),
            HubfileDownloadRecord(
                user_id=user_id, file_id=hubfile.id, download_cookie="d"
            ),
        ]
    )
    db.session.commit()


@pytest.mark.parametrize("through", ["service", "session"])
def test_the_file_records_of_an_account_stay_counted_without_it(
    test_client, make_user, make_dataset, make_hubfile, through
):
    with test_client.application.app_context():
        owner = make_user()
        hubfile = make_hubfile(make_dataset(owner))
        visitor = make_user("visitor@example.com")
        visitor_id, file_id = visitor.id, hubfile.id
        _record_both(hubfile, visitor_id)

        if through == "service":
            AuthenticationService().delete_account(visitor)
        else:
            db.session.delete(visitor)
            db.session.commit()

        assert db.session.get(User, visitor_id) is None
        for model in (HubfileViewRecord, HubfileDownloadRecord):
            [record] = model.query.filter_by(file_id=file_id).all()
            assert record.user_id is None


def test_the_files_of_a_draft_go_with_the_account_and_their_records_too(
    test_client, make_user, make_dataset, make_hubfile
):
    with test_client.application.app_context():
        user = make_user()
        hubfile = make_hubfile(make_dataset(user, doi=None))
        visitor = make_user("visitor@example.com")
        file_id = hubfile.id
        _record_both(hubfile, visitor.id)
        _record_both(hubfile, user.id)

        AuthenticationService().delete_account(user)

        assert db.session.get(Hubfile, file_id) is None
        assert HubfileViewRecord.query.filter_by(file_id=file_id).count() == 0
        assert HubfileDownloadRecord.query.filter_by(file_id=file_id).count() == 0


def test_the_uploads_of_an_account_go_with_it(
    test_client, make_user, store, takes_models
):
    from splent_io.splent_feature_hubfile.models import UploadSession
    from splent_io.splent_feature_hubfile.uploads import UploadSessionService

    with test_client.application.app_context():
        user = make_user()
        uploads = UploadSessionService()
        upload = uploads.open(user)
        uploads.stage_bytes(upload, "p1", "a.uvl", b"features\n    Root\n")
        db.session.commit()
        upload_id = upload.id

        AuthenticationService().delete_account(user)

        assert db.session.get(UploadSession, upload_id) is None
    assert not (store / "uploads" / upload_id).exists()
