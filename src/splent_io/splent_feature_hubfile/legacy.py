"""The layout of hubfile 0.4 and earlier, and moving its files to their keys.

hubfile 0.4 kept a file at a path made of its owner, its dataset and its
place in the dataset, and what flamapy (now uvl) derived from it beside it,
one folder per format::

    user_<owner>/dataset_<id>/uvl/<directory_path>/<name>
    user_<owner>/dataset_<id>/<format>/<directory_path>/<stem>.<extension>

Here each one goes to its key (storage.py)::

    datasets/<id>/src/<hubfile_id>
    datasets/<id>/derived/<hubfile_id>/<format>

and its row says so: storage_key, and storage_status with what was found.
Before it moves, the file is checked against its row, its size and its
checksum with the algorithm the checksum is in (sha256, or md5 for the rows
of uvlhub before 2.0), and the sha256 of its content is written down
whatever the checksum is (DM-16). It moves all the same if they differ, and
says ``mismatch``; a checksum of no known algorithm (the seeds') moves as
``unverified``; a row whose file is not there stays without a key, as
``missing``, and is looked for again on the next run. A file already at
the row's key is taken as the row's only when it matches it (a run cut
short); one that does not is someone else's, and the row stays without a
key, as ``conflict``, for an operator.

The command (``splent feature:hubfile storage-migrate``) goes dataset by
dataset and commits each one, so it can stop and run again: a row with a
key is done, and a file already at its key from a run cut short is taken as
it is. With ``source`` it reads the old layout from another folder (the
mirror the migration of uvlhub.io copies in), and links or copies from it
instead of moving. ``reverse`` takes every file back to the old layout,
before going back to hubfile 0.4.
"""

import hashlib
import logging
import os

from splent_io.splent_feature_hubfile import artifacts
from splent_io.splent_feature_hubfile.storage import (
    LocalStorageBackend,
    StorageService,
    checksum_algorithm,
    legacy_key,
    on_rollback,
)

logger = logging.getLogger(__name__)

OK = "ok"
MISSING = "missing"
MISMATCH = "mismatch"
UNVERIFIED = "unverified"
CONFLICT = "conflict"


def digests(path: str) -> dict:
    """The md5 and the sha256 of the file at ``path``, read once."""
    md5, sha256 = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(64 * 1024), b""):
            md5.update(chunk)
            sha256.update(chunk)
    return {"md5": md5.hexdigest(), "sha256": sha256.hexdigest()}


def verify(path: str, size, checksum) -> tuple[str, str | None, str]:
    """How the file at ``path`` compares with its row: (status, algorithm
    of the row's checksum, sha256 of the content)."""
    found = digests(path)
    algo = checksum_algorithm(checksum)
    if os.path.getsize(path) != size:
        status = MISMATCH
    elif algo is None:
        status = UNVERIFIED
    else:
        status = OK if found[algo] == checksum.strip().lower() else MISMATCH
    return status, algo, found["sha256"]


def _source_backend(storage: StorageService, source: str | None):
    return LocalStorageBackend(source) if source else storage.backend


def _derived_pairs(storage, hubfile, owner_id):
    """(old key, key) of each derived format of the file's type."""
    for derived in artifacts.derived_formats(artifacts.type_of(hubfile)):
        yield (
            storage.legacy_derived_key(
                hubfile, derived.name, derived.extension, owner_id=owner_id
            ),
            storage.derived_key(hubfile, derived.name),
        )


def settle(hubfile, owner_id, storage=None, source=None, link=False, session=None):
    """Move ``hubfile`` from the old layout to its key, check it, and fill
    its row. Answers its status. A file already under a key is left alone.

    Within the store the file is renamed, and a rollback of ``session``
    renames it back. From ``source`` it is linked when ``link`` and the
    source is in the store's file system, copied otherwise, and the source
    stays.
    """
    if hubfile.storage_key:
        return hubfile.storage_status or OK
    storage = storage or StorageService()
    origin = _source_backend(storage, source)
    old_key = storage.legacy_source_key(hubfile, owner_id=owner_id)
    key = storage.source_key(hubfile.dataset_id, hubfile.id)

    if storage.backend.exists(key) and not origin.exists(old_key):
        # A run cut short moved it and did not commit: it is the file, if it
        # is the row's.
        with storage.backend.local_file(key) as path:
            status, algo, sha256 = verify(path, hubfile.size, hubfile.checksum)
        if status == MISMATCH:
            hubfile.storage_status = CONFLICT
            hubfile.checksum_algo = algo
            return CONFLICT
    elif origin.exists(old_key):
        with origin.local_file(old_key) as path:
            status, algo, sha256 = verify(path, hubfile.size, hubfile.checksum)
            if source is None:
                storage.backend.move(old_key, key)
                on_rollback(lambda: storage.backend.move(key, old_key), session)
            else:
                _bring(storage, key, path, link)
                on_rollback(lambda: storage.backend.delete(key), session)
        for old, new in _derived_pairs(storage, hubfile, owner_id):
            if not origin.exists(old) or storage.backend.exists(new):
                continue
            if source is None:
                storage.backend.move(old, new)
                on_rollback(
                    lambda old=old, new=new: storage.backend.move(new, old), session
                )
            else:
                with origin.local_file(old) as path:
                    _bring(storage, new, path, link)
    else:
        hubfile.storage_status = MISSING
        hubfile.checksum_algo = checksum_algorithm(hubfile.checksum)
        return MISSING

    hubfile.storage_key = key
    hubfile.storage_status = status
    hubfile.checksum_algo = algo
    hubfile.content_sha256 = sha256
    return status


def _bring(storage, key, path, link):
    """Place the file at ``path`` from another folder at ``key``: linked
    when asked (and the folder is in the store's file system), copied
    otherwise."""
    if link:
        storage.backend.put(key, path)
    else:
        _copy(storage, key, path)


def _copy(storage, key, path):
    """A copy, never a link, of a file outside the store."""
    with storage.backend.writing(key) as target:
        with open(path, "rb") as source, open(target, "wb") as copy:
            for chunk in iter(lambda: source.read(64 * 1024), b""):
                copy.write(chunk)


def unsettle(hubfile, owner_id, storage=None) -> bool:
    """Take ``hubfile`` back from its key to the old layout. False when its
    place there is taken (two files at one place, which the old layout
    cannot hold); it stays under its key then."""
    storage = storage or StorageService()
    if not hubfile.storage_key:
        return True
    old_key = storage.legacy_source_key(hubfile, owner_id=owner_id)
    if storage.backend.exists(old_key):
        return False
    storage.backend.move(hubfile.storage_key, old_key)
    for old, new in _derived_pairs(storage, hubfile, owner_id):
        if storage.backend.exists(new) and not storage.backend.exists(old):
            storage.backend.move(new, old)
    hubfile.storage_key = None
    hubfile.storage_status = None
    return True


def prune(storage, owner_id, dataset_id) -> None:
    """Remove the folders of the old layout a dataset's move left empty."""
    root = storage.backend.local_path(legacy_key(owner_id, dataset_id))
    if not root or not os.path.isdir(root):
        return
    for folder, _, _ in sorted(os.walk(root), key=lambda entry: -len(entry[0])):
        try:
            os.rmdir(folder)
        except OSError:
            pass  # not empty: something no row names stays, for the operator
    parent = os.path.dirname(root)
    try:
        os.rmdir(parent)
    except OSError:
        pass


def legacy_files(storage, source=None) -> set[str]:
    """Every file key of the old layout, user_*/dataset_*/..."""
    origin = _source_backend(storage, source)
    found = set()
    for user in origin.children(""):
        if not user.startswith("user_"):
            continue
        for dataset in origin.children(user):
            if dataset.startswith("dataset_"):
                found.update(origin.keys(f"{user}/{dataset}"))
    return found


def expected_keys(storage, row) -> set[str]:
    """The keys of the old layout a row (with its owner) accounts for: its
    file and what is derived from it."""
    keys = {storage.legacy_source_key(row, owner_id=row.user_id)}
    for old, _ in _derived_pairs(storage, row, row.user_id):
        keys.add(old)
    return keys
