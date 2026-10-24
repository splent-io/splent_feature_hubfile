"""The upload routes stage by upload_id, and what comes from the client is
never a path (HF-1, HF-4).

/hubfile/upload, /hubfile/upload-github and /hubfile/delete built paths in
the user's temp folder from client input, so a name with folders or '..'
wrote or deleted files anywhere the app could reach (A03-01). A file is
stored under a key now, the upload's and its row's, and its name is only a
column; an id that is not one, or another account's upload, is not there.
"""

import io
import os

import pytest

from splent_io.splent_feature_hubfile.uploads import new_upload_id


@pytest.fixture
def signed_in(test_client, storage, make_user, takes_models):
    with test_client.application.app_context():
        user_id = make_user(email="stager@example.com").id
    with test_client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
    return user_id


def _upload(
    test_client, upload_id, name="model.uvl", data=b"features\n    root", part="p1"
):
    return test_client.post(
        "/hubfile/upload",
        data={"upload_id": upload_id, "uuid": part, "file": (io.BytesIO(data), name)},
        content_type="multipart/form-data",
    )


def test_a_name_with_folders_is_only_a_name(test_client, signed_in, store):
    upload_id = new_upload_id()

    response = _upload(test_client, upload_id, name="../../outside.uvl")

    assert response.status_code == 200
    assert response.get_json()["files"][0]["name"] == "outside.uvl"
    assert not (store.parent / "outside.uvl").exists()
    assert len(os.listdir(store / "uploads" / upload_id)) == 1


@pytest.mark.parametrize(
    "upload_id, part",
    [("../escape", "p1"), ("a" * 31, "p1"), (None, "a/b"), (None, "..")],
)
def test_an_id_that_is_not_one_is_refused(
    test_client, signed_in, store, upload_id, part
):
    response = _upload(test_client, upload_id or new_upload_id(), part=part)

    assert response.status_code in (400, 404)
    assert not (store / "uploads").exists() or all(
        not os.listdir(store / "uploads" / name)
        for name in os.listdir(store / "uploads")
    )


def test_the_upload_of_another_account_is_not_there(
    test_client, signed_in, make_user, login
):
    upload_id = new_upload_id()
    assert _upload(test_client, upload_id).status_code == 200
    with test_client.application.app_context():
        make_user("thief@example.com")
    test_client.get("/logout")
    login("thief@example.com")

    assert _upload(test_client, upload_id, part="p2").status_code == 404
    deleted = test_client.post(
        "/hubfile/delete", json={"upload_id": upload_id, "part": "p1"}
    )
    cleared = test_client.post("/hubfile/clear_temp", json={"upload_id": upload_id})
    assert (deleted.status_code, cleared.status_code) == (404, 404)


def test_delete_takes_a_part_out_of_the_upload(test_client, signed_in, store):
    upload_id = new_upload_id()
    _upload(test_client, upload_id, part="p1")
    _upload(test_client, upload_id, name="other.uvl", part="p2")

    missing = test_client.post(
        "/hubfile/delete", json={"upload_id": upload_id, "part": "nope"}
    )
    deleted = test_client.post(
        "/hubfile/delete", json={"upload_id": upload_id, "part": "p1"}
    )

    assert (missing.status_code, deleted.status_code) == (404, 200)
    assert len(os.listdir(store / "uploads" / upload_id)) == 1
