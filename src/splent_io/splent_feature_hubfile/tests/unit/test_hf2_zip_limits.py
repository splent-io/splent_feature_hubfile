"""HF-2 (P0): an uploaded ZIP unpacks to no more than the hub takes.

Regression tests for 04-plancha-uvlhub3.md §4.7 HF-2. _safe_extract_zip
kept every member inside the staging folder (zip slip), but unpacked as many
files and bytes as a ZIP held, so a few kilobytes of ZIP bomb could fill the
disk of the hub.

The F0 limits, done here: HUBFILE_MAX_UNZIPPED_BYTES and HUBFILE_MAX_FILES
for all the ZIPs of one upload together, checked before anything unpacks and
counted again as it does, and HUBFILE_MAX_ZIP_RATIO for a member of more than 1 MiB that
grows suspiciously. A refused ZIP leaves nothing unpacked behind.

Unpacking in the background (HF-6) waits for the task runner of F3/F5.
"""

import logging
import os
import zipfile

import pytest

from splent_io.splent_feature_hubfile.config import (
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_UNZIPPED_BYTES,
    DEFAULT_MAX_ZIP_RATIO,
)
from splent_io.splent_feature_hubfile.services import (
    UploadIngestService,
    ZipLimitError,
)

MiB = 1024 * 1024


def _ingest(**limits):
    return UploadIngestService(logging.getLogger("test"), **limits)


def _models(name):
    """What the hub of these tests takes: UVL models."""
    return name.lower().endswith(".uvl")


def _zip(path, members, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    return root


def test_a_zip_bomb_is_refused_before_it_unpacks(root):
    # 64 MiB of zeros compress to some 64 KiB: a thousand times.
    _zip(root / "bomb.zip", {"bomb.uvl": b"\0" * (64 * MiB)})

    with pytest.raises(ZipLimitError, match="ZIP bomb"):
        _ingest().prepare_files(str(root), takes=_models)

    assert not (root / "_extracted_zips").exists()


def test_a_zip_with_too_many_files_is_refused(root):
    _zip(root / "many.zip", {f"m{i}.uvl": "features\n    A" for i in range(11)})

    with pytest.raises(ZipLimitError, match="11 files"):
        _ingest(max_files=10).prepare_files(str(root), takes=_models)


def test_a_zip_that_unpacks_to_too_many_bytes_is_refused(root):
    _zip(root / "big.zip", {"big.uvl": os.urandom(2048)}, zipfile.ZIP_STORED)

    with pytest.raises(ZipLimitError, match="more than an upload may hold"):
        _ingest(max_bytes=1024).prepare_files(str(root), takes=_models)


def test_the_zips_of_one_upload_share_the_limits(root):
    _zip(root / "a.zip", {f"a{i}.uvl": "features\n    A" for i in range(6)})
    _zip(root / "b.zip", {f"b{i}.uvl": "features\n    B" for i in range(6)})

    with pytest.raises(ZipLimitError):
        _ingest(max_files=10).prepare_files(str(root), takes=_models)


def test_an_ordinary_zip_of_models_still_unpacks(root):
    _zip(
        root / "models.zip",
        {f"family/m{i}.uvl": f"features\n    M{i}\n" * 20 for i in range(50)},
    )

    stage_dir, staged = _ingest().prepare_files(str(root), takes=_models)

    assert len(staged) == 50


def test_the_limits_are_settings(test_client):
    config = test_client.application.config
    assert config["HUBFILE_MAX_UNZIPPED_BYTES"] == DEFAULT_MAX_UNZIPPED_BYTES
    assert config["HUBFILE_MAX_FILES"] == DEFAULT_MAX_FILES
    assert config["HUBFILE_MAX_ZIP_RATIO"] == DEFAULT_MAX_ZIP_RATIO


def test_the_app_settings_are_what_the_service_applies(test_client, root, monkeypatch):
    monkeypatch.setitem(test_client.application.config, "HUBFILE_MAX_FILES", 2)
    _zip(root / "three.zip", {f"m{i}.uvl": "features\n    A" for i in range(3)})

    with test_client.application.app_context():
        with pytest.raises(ZipLimitError, match="3 files"):
            _ingest().prepare_files(str(root))
