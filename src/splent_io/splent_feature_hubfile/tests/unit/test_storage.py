"""The storage layout is dataset's, handed on by hubfile's storage module.

hubfile builds on dataset's helpers instead of owning the layout, so dataset
needs nothing from hubfile to find, zip or move a dataset's files, and the
paths are the ones hubfile wrote to while it owned them.
"""

import os

from splent_io.splent_feature_hubfile import storage


def test_the_helpers_are_datasets():
    from splent_io.splent_feature_dataset import storage as dataset_storage

    assert storage.storage_root is dataset_storage.storage_root
    assert storage.dataset_dir is dataset_storage.dataset_dir


def test_the_files_stay_where_hubfile_wrote_them(tmp_path, monkeypatch):
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path))

    assert storage.storage_root() == os.path.join(str(tmp_path), "hubfile")
    assert storage.dataset_dir(3, 4) == os.path.join(
        str(tmp_path), "hubfile", "user_3", "dataset_4"
    )
