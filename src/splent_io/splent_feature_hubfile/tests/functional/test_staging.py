"""The upload staging area only takes plain file names.

/hubfile/upload, /hubfile/upload-github and /hubfile/delete built paths in
the user's temp folder from client input, so a name with folders or '..'
wrote or deleted files anywhere the app could reach (A03-01). The same fix
as uvlhub 2.12.1.
"""

import io
import os

import pytest


@pytest.fixture
def signed_in(test_client, storage, make_user):
    with test_client.application.app_context():
        user = make_user(email="stager@example.com")
        user_id, temp_folder = user.id, user.temp_folder()
    with test_client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
    return temp_folder


@pytest.mark.parametrize(
    "uuid, filename",
    [("ok", "sub/model.uvl"), ("a/b", "model.uvl"), ("..", "model.uvl")],
)
def test_upload_rejects_names_that_are_not_a_single_file_name(
    test_client, signed_in, uuid, filename
):
    response = test_client.post(
        "/hubfile/upload",
        data={"uuid": uuid, "file": (io.BytesIO(b"features\n    root"), filename)},
        content_type="multipart/form-data",
    )

    assert response.status_code == 400


def test_upload_saves_a_plain_name_in_the_temp_folder(test_client, signed_in):
    response = test_client.post(
        "/hubfile/upload",
        data={"uuid": "u1", "file": (io.BytesIO(b"features\n    root"), "model.uvl")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert response.get_json()["filename"] == "u1_model.uvl"
    assert os.path.isfile(os.path.join(signed_in, "u1_model.uvl"))


@pytest.mark.parametrize("filename", ["sub/model.uvl", "..", ".", "../../outside.uvl"])
def test_delete_rejects_names_that_are_not_a_single_file_name(
    test_client, signed_in, filename
):
    response = test_client.post("/hubfile/delete", json={"filename": filename})

    assert response.status_code == 400


def test_delete_removes_a_plain_name_from_the_temp_folder(test_client, signed_in):
    os.makedirs(signed_in, exist_ok=True)
    with open(os.path.join(signed_in, "u2_model.uvl"), "w") as fh:
        fh.write("features")

    response = test_client.post("/hubfile/delete", json={"filename": "u2_model.uvl"})

    assert response.status_code == 200
    assert not os.path.exists(os.path.join(signed_in, "u2_model.uvl"))
