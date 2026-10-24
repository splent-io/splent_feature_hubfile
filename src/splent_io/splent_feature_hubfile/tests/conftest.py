import os

import pytest

from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

PASSWORD = "secret-123456"


@pytest.fixture(autouse=True)
def _a_store_of_its_own(tmp_path, monkeypatch):
    """Every test keeps its files under tmp_path. The test app is the
    product's, with the product's protected uploads, and the tests that did
    not point them elsewhere wrote into the store of the dev app, whose ids
    the test database repeats: a dataset deleted here sent the dev app's
    files of the same id to the trash."""
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))


@pytest.fixture
def storage(tmp_path, monkeypatch, test_app):
    """Point the hub's storage (PROTECTED_UPLOADS_DIR, and HUBFILE_STORAGE_ROOT
    whatever the product sets it to) and the temp folders (UPLOADS_DIR) at
    tmp_path."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setitem(
        test_app.config, "HUBFILE_STORAGE_ROOT", str(tmp_path / "protected" / "hubfile")
    )
    return tmp_path


@pytest.fixture
def store(storage):
    """The store under tmp_path, as a folder."""
    return storage / "protected" / "hubfile"


@pytest.fixture
def isolated_artifacts(monkeypatch):
    """Register file types, validators and handlers for one test only."""
    from splent_io.splent_feature_hubfile import artifacts

    for name in ("_types", "_validators", "_handlers", "_removal_handlers", "_derived"):
        registry = getattr(artifacts, name)
        monkeypatch.setattr(
            artifacts,
            name,
            {k: (list(v) if isinstance(v, list) else v) for k, v in registry.items()},
        )
    return artifacts


@pytest.fixture
def takes_models(isolated_artifacts, monkeypatch, test_app):
    """A hub that takes .uvl and .txt files, the "model" type, 1 KB at most,
    and ZIPs of 64 KB, whatever types the features of the product register:
    the tests of the uploads know what the hub takes."""
    artifacts = isolated_artifacts
    for name in list(artifacts._types):
        del artifacts._types[name]
    artifacts.register_artifact_type(
        "model",
        "test model",
        extensions="TEST_MODEL_EXTENSIONS",
        max_size="TEST_MODEL_MAX_SIZE",
        folder="models",
    )
    monkeypatch.setitem(test_app.config, "TEST_MODEL_EXTENSIONS", [".uvl", ".txt"])
    monkeypatch.setitem(test_app.config, "TEST_MODEL_MAX_SIZE", 1024)
    monkeypatch.setitem(test_app.config, "HUBFILE_ZIP_MAX_SIZE", 64 * 1024)
    return artifacts


@pytest.fixture
def make_user():
    from splent_io.splent_feature_auth.repositories import UserRepository

    def _make(email="ada@example.com"):
        return UserRepository().create(email=email, password=PASSWORD, active=True)

    return _make


@pytest.fixture
def make_dataset():
    from splent_io.splent_feature_dataset.models import (
        DataSet,
        DSMetaData,
        PublicationType,
    )
    from splent_framework.db import db

    def _make(user, doi="10.1234/test1", title="Test dataset"):
        meta = DSMetaData(
            title=title,
            description="d",
            publication_type=PublicationType.BOOK,
            dataset_doi=doi,
        )
        db.session.add(meta)
        db.session.flush()
        dataset = DataSet(user_id=user.id, ds_meta_data_id=meta.id)
        db.session.add(dataset)
        db.session.commit()
        return dataset

    return _make


@pytest.fixture
def make_hubfile(storage):
    """Store a UVL file as a file of the dataset, under its key."""
    from splent_framework.db import db

    from splent_io.splent_feature_hubfile.services import HubfileService

    def _make(dataset, name="model.uvl", content="features\n    Root\n", directory=""):
        folder = storage / "sources"
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w") as f:
            f.write(content)
        hubfile = HubfileService().create_from_file(
            dataset.id, path, directory_path=directory
        )
        db.session.commit()
        return hubfile

    return _make


@pytest.fixture
def make_legacy_hubfile(store):
    """A file as hubfile 0.4 left it: in its owner's folder, with a row that
    has no key yet."""
    from splent_framework.db import db

    from splent_io.splent_feature_hubfile.models import Hubfile
    from splent_io.splent_feature_hubfile.storage import sha256_of

    def _make(
        dataset,
        name="model.uvl",
        content="features\n    Root\n",
        directory="",
        checksum=None,
    ):
        folder = store / f"user_{dataset.user_id}" / f"dataset_{dataset.id}" / "uvl"
        if directory:
            folder = folder.joinpath(*directory.split("/"))
        os.makedirs(folder, exist_ok=True)
        path = folder / name
        path.write_text(content)
        hubfile = Hubfile(
            name=name,
            directory_path=directory,
            checksum=checksum if checksum is not None else sha256_of(str(path)),
            size=os.path.getsize(path),
            dataset_id=dataset.id,
            # As hubfile0002_storage reads it off the name.
            artifact_type="uvl" if name.lower().endswith(".uvl") else "file",
        )
        db.session.add(hubfile)
        db.session.commit()
        return hubfile

    return _make


@pytest.fixture
def login(test_client):
    def _login(email="ada@example.com"):
        test_client.post("/login", data={"email": email, "password": PASSWORD})

    return _login
