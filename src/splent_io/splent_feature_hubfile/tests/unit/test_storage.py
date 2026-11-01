"""The storage by key (HF-3): its keys never leave the store, nothing is
written over, and a file of the store is linked where another one is copied.

The root is HUBFILE_STORAGE_ROOT, or the "hubfile" folder of the protected
uploads hubfile 0.4 wrote to, so the files it left are found where they are.
"""

import os
import types

import pytest

from splent_io.splent_feature_hubfile import storage
from splent_io.splent_feature_hubfile.storage import (
    LocalStorageBackend,
    StorageKeyError,
    StorageService,
    check_key,
    checksum_algorithm,
    derived_name,
)


def _hubfile(**fields):
    defaults = {"id": 7, "dataset_id": 3, "name": "model.uvl", "directory_path": ""}
    return types.SimpleNamespace(**{**defaults, **fields})


def test_the_root_is_the_folder_hubfile_04_wrote_to(tmp_path, monkeypatch):
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path))
    monkeypatch.delenv("HUBFILE_STORAGE_ROOT", raising=False)

    assert storage.storage_root({}) == os.path.join(str(tmp_path), "hubfile")
    assert (
        storage.storage_root({"HUBFILE_STORAGE_ROOT": "/data/files"}) == "/data/files"
    )
    # The layout of hubfile 0.4, which the features above wrote their
    # samples to, is still where it was.
    assert storage.dataset_dir(3, 4) == os.path.join(
        str(tmp_path), "hubfile", "user_3", "dataset_4"
    )


def test_a_backend_that_does_not_exist_is_refused(tmp_path):
    with pytest.raises(ValueError, match="No storage backend"):
        storage.backend_for({"HUBFILE_STORAGE_BACKEND": "s3"})


def test_keys_name_the_dataset_and_the_file_and_never_the_owner():
    service = StorageService(LocalStorageBackend("/store"))
    hubfile = _hubfile(directory_path="nested/deep", name="Ünïcode model.uvl")

    assert service.source_key(3, 7) == "datasets/3/src/7"
    assert service.source_key(3, 7, "1a2b") == "datasets/3/src/7-1a2b"
    assert service.derived_key(hubfile, "glencoe") == "datasets/3/derived/7/glencoe"
    assert service.staged_key("a" * 32, 5) == f"uploads/{'a' * 32}/5"
    assert service.legacy_source_key(hubfile, owner_id=9) == (
        "user_9/dataset_3/uvl/nested/deep/Ünïcode model.uvl"
    )
    assert service.legacy_derived_key(hubfile, "glencoe", ".json", owner_id=9) == (
        "user_9/dataset_3/glencoe/nested/deep/Ünïcode model.json"
    )


@pytest.mark.parametrize(
    "key", ["", "/etc/passwd", "a/../b", "../a", "a//b", "a/./b", "a\\b", "a\0b"]
)
def test_a_key_never_leaves_the_store(tmp_path, key):
    with pytest.raises(StorageKeyError):
        check_key(key)
    backend = LocalStorageBackend(str(tmp_path))
    with pytest.raises(StorageKeyError):
        backend.delete(key)


def test_put_never_writes_over_a_file_and_links_only_its_own(tmp_path):
    backend = LocalStorageBackend(str(tmp_path / "store"))
    outside = tmp_path / "outside.uvl"
    outside.write_text("one")
    inside = tmp_path / "store" / "tmp" / "staged.uvl"
    inside.parent.mkdir(parents=True)
    inside.write_text("two")

    backend.put("datasets/1/src/1", str(outside))
    backend.put("datasets/1/src/2", str(inside))

    first = backend.path("datasets/1/src/1")
    second = backend.path("datasets/1/src/2")
    # A file from elsewhere is copied, one of the store's linked.
    assert os.stat(first).st_ino != os.stat(outside).st_ino
    assert os.stat(second).st_ino == os.stat(inside).st_ino
    # Writing a key again replaces the name, never the bytes another name
    # shares: the link (the mirror of a migration) keeps its content.
    replacement = tmp_path / "store" / "tmp" / "new.uvl"
    replacement.write_text("three")
    backend.put("datasets/1/src/2", str(replacement))
    assert open(second).read() == "three"
    assert inside.read_text() == "two"
    assert not [
        name for name in os.listdir(os.path.dirname(first)) if name.endswith(".part")
    ]


def test_writing_lands_whole_or_not_at_all(tmp_path):
    backend = LocalStorageBackend(str(tmp_path))
    with backend.writing("datasets/1/derived/1/glencoe") as path:
        with open(path, "w") as handle:
            handle.write("{}")
    with pytest.raises(RuntimeError):
        with backend.writing("datasets/1/derived/1/splot") as path:
            with open(path, "w") as handle:
                handle.write("half")
            raise RuntimeError("the writer failed")

    assert backend.exists("datasets/1/derived/1/glencoe")
    assert not backend.exists("datasets/1/derived/1/splot")
    assert backend.children("datasets/1/derived/1") == ["glencoe"]


def test_move_delete_and_list(tmp_path):
    backend = LocalStorageBackend(str(tmp_path))
    with backend.writing("datasets/1/src/1") as path:
        open(path, "w").write("a")
    with backend.writing("datasets/1/src/2") as path:
        open(path, "w").write("b")

    assert list(backend.keys("datasets/1")) == ["datasets/1/src/1", "datasets/1/src/2"]
    backend.move("datasets/1", "trash/x_dataset_1")
    assert not backend.exists("datasets/1")
    assert sorted(backend.keys("trash")) == [
        "trash/x_dataset_1/src/1",
        "trash/x_dataset_1/src/2",
    ]
    backend.move("datasets/9", "trash/nothing")  # nothing there is no error
    backend.delete("trash")
    assert list(backend.keys("")) == []


def test_temporaries_go_and_the_old_ones_are_swept(tmp_path):
    service = StorageService(LocalStorageBackend(str(tmp_path)))
    with service.temporary_dir() as folder:
        assert folder.startswith(str(tmp_path / "tmp"))
        open(os.path.join(folder, "x"), "w").write("x")
    assert service.backend.children("tmp") == []

    left = service.temporary_file("download.zip")
    open(left, "w").write("zip")
    old = os.path.dirname(left)
    os.utime(old, (0, 0))

    assert service.sweep_temporaries(3600, dry_run=True) == 1
    assert os.path.exists(left)
    assert service.sweep_temporaries(3600) == 1
    assert not os.path.exists(old)


@pytest.mark.parametrize(
    "checksum, algo",
    [
        ("a" * 64, "sha256"),
        ("ABCDEF0123456789" * 4, "sha256"),
        ("b" * 32, "md5"),
        ("checksum3", None),
        ("", None),
        (None, None),
    ],
)
def test_the_algorithm_of_a_checksum_is_read_off_its_shape(checksum, algo):
    assert checksum_algorithm(checksum) == algo


def test_what_is_derived_takes_the_stem_of_the_name():
    assert derived_name("model.uvl", ".json") == "model.json"
    assert derived_name("my.model.UVL", ".cnf") == "my.model.cnf"
    assert derived_name("model", ".splx") == "model.splx"


def test_a_file_is_read_from_a_path_with_its_extension(tmp_path):
    """The readers of flamapy and factlabel go by the extension, which a key
    does not carry: the path they get carries it, a link to the content."""
    service = StorageService(LocalStorageBackend(str(tmp_path)))
    source = tmp_path / "m.uvl"
    source.write_text("features")
    service.backend.put("datasets/3/src/7", str(source))
    hubfile = _hubfile(storage_key="datasets/3/src/7", name="Pizza Model.UVL")

    with service.local_file(hubfile) as path:
        assert path.endswith(".uvl")
        assert open(path).read() == "features"
        assert (
            os.stat(path).st_ino
            == os.stat(service.backend.path("datasets/3/src/7")).st_ino
        )
    assert not os.path.exists(path)


# ── A readable copy beside what was published ────────────────────────────────


def test_a_repaired_copy_is_what_is_read_and_the_published_file_stays(tmp_path):
    service = StorageService(LocalStorageBackend(str(tmp_path)))
    hubfile = _hubfile(id=7, dataset_id=3, name="model.uvl", storage_key=None)
    hubfile.storage_key = service.source_key(3, 7)
    published = tmp_path / "published.uvl"
    published.write_text("features\n    Root/With.Dots\n")
    service.backend.put(hubfile.storage_key, str(published))

    assert not service.has_readable(hubfile)
    assert service.read_readable_text(hubfile) == (
        "features\n    Root/With.Dots\n",
        False,
    )

    repaired = tmp_path / "repaired.uvl"
    repaired.write_text('features\n    "Root/With.Dots"\n')
    service.put_readable(hubfile, str(repaired))

    assert service.has_readable(hubfile)
    assert service.read_readable_text(hubfile) == (
        'features\n    "Root/With.Dots"\n',
        True,
    )
    with service.readable_file(hubfile) as path:
        assert path.endswith(".uvl")
        assert open(path).read().startswith('features\n    "Root')
    # What was published is still the file's content.
    assert service.read_text(hubfile) == "features\n    Root/With.Dots\n"
