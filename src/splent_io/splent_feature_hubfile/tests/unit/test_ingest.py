"""Upload staging (zip extraction, folders, duplicates, path traversal). The
LaTeX export went to the uvl feature, with its tests."""

import logging
import os
import zipfile

import pytest

from splent_io.splent_feature_hubfile.services import (
    HubfileService,
    UploadIngestService,
)


def _ingest():
    return UploadIngestService(logging.getLogger("test"))


def _models(name):
    """What the hub of these tests takes: UVL models, whatever the case."""
    return name.lower().endswith(".uvl")


def test_strip_uuid_prefix_removes_a_leading_uuid():
    ingest = UploadIngestService(logging.getLogger("test"))
    name = "12345678-1234-1234-1234-123456789012_model.uvl"

    assert ingest._strip_uuid_prefix(name) == "model.uvl"


def test_strip_uuid_prefix_leaves_plain_names_untouched():
    ingest = UploadIngestService(logging.getLogger("test"))

    assert ingest._strip_uuid_prefix("model.uvl") == "model.uvl"


def test_calculate_checksum_is_stable_for_the_same_content(tmp_path):
    file_a = tmp_path / "a.uvl"
    file_a.write_text("features\n    Root")
    file_b = tmp_path / "b.uvl"
    file_b.write_text("features\n    Root")

    assert HubfileService._calculate_checksum(
        str(file_a)
    ) == HubfileService._calculate_checksum(str(file_b))


def test_calculate_checksum_differs_for_different_content(tmp_path):
    file_a = tmp_path / "a.uvl"
    file_a.write_text("features\n    Root")
    file_b = tmp_path / "b.uvl"
    file_b.write_text("features\n    Other")

    assert HubfileService._calculate_checksum(
        str(file_a)
    ) != HubfileService._calculate_checksum(str(file_b))


def test_prepare_files_collects_loose_and_zipped_files(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    (root / "a.uvl").write_text("features\n    A")
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr("b.uvl", "features\n    B")

    stage_dir, staged = _ingest().prepare_files(str(root), takes=_models)

    assert sorted(os.path.basename(p) for p in staged) == ["a.uvl", "b.uvl"]
    assert os.path.isdir(stage_dir)


def test_prepare_files_takes_an_extension_in_any_case(tmp_path):
    """A Model.UVL is a model, loose or in a ZIP (UV-2)."""
    root = tmp_path / "temp"
    root.mkdir()
    (root / "A.UVL").write_text("features\n    A")
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr("b.Uvl", "features\n    B")

    _stage_dir, staged = _ingest().prepare_files(str(root), takes=_models)

    assert sorted(os.path.basename(p) for p in staged) == ["A.UVL", "b.Uvl"]


def test_prepare_files_preserves_folders_from_a_zip(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr("subsystems/auth/login.uvl", "features\n    Login")
        zf.writestr("subsystems/payment/checkout.uvl", "features\n    Checkout")
        zf.writestr("root_model.uvl", "features\n    Root")

    stage_dir, staged = _ingest().prepare_files(str(root), takes=_models)

    rel = sorted(os.path.relpath(p, stage_dir) for p in staged)
    assert rel == [
        "root_model.uvl",
        os.path.join("subsystems", "auth", "login.uvl"),
        os.path.join("subsystems", "payment", "checkout.uvl"),
    ]


def test_prepare_files_strips_a_single_wrapper_folder(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr("my_dataset/a/x.uvl", "features\n    X")
        zf.writestr("my_dataset/b/y.uvl", "features\n    Y")

    stage_dir, staged = _ingest().prepare_files(str(root), takes=_models)

    rel = sorted(os.path.relpath(p, stage_dir) for p in staged)
    assert rel == [os.path.join("a", "x.uvl"), os.path.join("b", "y.uvl")]


def test_prepare_files_keeps_same_name_files_in_different_folders(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr("a/model.uvl", "features\n    A")
        zf.writestr("b/model.uvl", "features\n    B")

    _, staged = _ingest().prepare_files(str(root), takes=_models)

    assert len(staged) == 2


def test_sanitize_rel_dir_drops_traversal_and_normalizes(tmp_path):
    ingest = _ingest()
    assert ingest._sanitize_rel_dir("../../etc") == "etc"
    assert ingest._sanitize_rel_dir("a/./b/../c") == "a/b/c"
    assert ingest._sanitize_rel_dir("/abs/path/") == "abs/path"
    assert ingest._sanitize_rel_dir(".") == ""


def test_prepare_files_deduplicates_identical_content(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    (root / "a.uvl").write_text("same content")
    with zipfile.ZipFile(root / "models.zip", "w") as zf:
        zf.writestr(
            "a.uvl", "same content"
        )  # identical bytes AND name -> deduplicated by (name, hash)

    _, staged = _ingest().prepare_files(str(root), takes=_models)

    assert len(staged) == 1


def test_prepare_files_raises_when_no_uvl_files(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    (root / "readme.txt").write_text("not a model")

    with pytest.raises(ValueError, match="No file this hub takes"):
        _ingest().prepare_files(str(root), takes=_models)


@pytest.mark.parametrize("member", ["../escape.uvl", "../dest_too/escape.uvl"])
def test_safe_extract_zip_rejects_path_traversal(tmp_path, member):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr(member, "pwned")
    dest = tmp_path / "dest"
    dest.mkdir()

    with pytest.raises(ValueError, match="Zip slip"):
        _ingest()._safe_extract_zip(str(evil), str(dest))
