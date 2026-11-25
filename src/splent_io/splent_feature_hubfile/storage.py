"""Where the hub keeps its files: one storage, by key (HF-3).

Every byte a dataset holds is stored under a key, never under a path built
by hand:

    datasets/<dataset_id>/src/<hubfile_id>               a file of a dataset
    datasets/<dataset_id>/derived/<hubfile_id>/<format>  what is derived from it
    uploads/<upload_id>/<staged_id>                      a file staged for an upload
    tmp/<stamp>-<token>/                                 temporaries, swept once expired
    trash/<stamp>_dataset_<dataset_id>/                  what a deletion took (DL-2)

A key names neither the owner nor the file: a transfer is an UPDATE of the
dataset's owner, and a name with spaces, accents or a '..' in it is only a
column of its row. Hubfile.storage_key says where a file is. A row without
one is still in the layout of hubfile 0.4 and earlier,
user_<owner>/dataset_<id>/<format>/<directory_path>/<name>, and is read from
there until ``splent feature:hubfile storage-migrate`` moves it
(commands.py, where the README's table of the two layouts comes from).

The keys live in a backend. LocalStorageBackend keeps them under
HUBFILE_STORAGE_ROOT, by default the "hubfile" folder of the product's
protected uploads, which production mounts as a volume, so the files of
hubfile 0.4 are found where they are and moving them is a rename.
StorageBackend is what another one (S3) implements.

Nothing is written over: a file is written next to its key and renamed onto
it, so a hard link into the store (how a migration may fill it)
never changes the copy it came from.

Inside a transaction a file is placed at its key at once, and the
transaction decides what stays: once it commits, the copy the file came from
goes (a staged upload, say); if it rolls back, the file placed goes. So a
committed row always has its bytes, and a refused upload leaves none behind.
The files of a deleted dataset go to the trash once the deletion commits.

What a publication deposits is written from a manifest of the dataset's
files (PB-7): the rows, in a fixed order, each with where it goes in the
archive and the key it is read from, so the same files make the same
archive byte for byte, and nothing a crash left in a folder goes with it.
The archive is written next to its name and renamed onto it, like any
file of the store.
"""

import hashlib
import logging
import os
import secrets
import shutil
import tempfile
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

import pytz
from flask import current_app, has_app_context, send_file
from sqlalchemy import event
from sqlalchemy.orm import Session
from werkzeug.security import safe_join

from splent_framework.db import db
from splent_framework.utils.path_utils import protected_uploads_dir

logger = logging.getLogger(__name__)

#: The folder under the protected uploads directory that holds the store
#: when HUBFILE_STORAGE_ROOT is empty, the one hubfile 0.4 wrote to.
STORAGE_FOLDER = "hubfile"
DATASETS = "datasets"
UPLOADS = "uploads"
TEMPORARY = "tmp"
TRASH = "trash"
#: The folder of a dataset's own files in the layout of hubfile 0.4, next to
#: one folder per derived format.
LEGACY_SOURCE_FOLDER = "uvl"
#: The derived artifact that holds a repaired, readable copy of a file.
READABLE = "readable"

CHUNK = 64 * 1024


class StorageKeyError(ValueError):
    """A key that would leave the store, or that no file can have."""


#: The time every entry of a manifest's archive says it was written: the
#: earliest a ZIP can hold, so the bytes depend on the files alone.
ARCHIVE_TIME = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class ManifestEntry:
    """A file of a deposit: where it goes in the archive, the key it is
    read from, and what the row says it is (unknown for what is derived)."""

    path: str
    key: str
    size: int | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class Manifest:
    """What a deposit of a dataset holds (StorageService.manifest).

    ``entries`` in the order the archive holds them, by their path.
    ``absent`` names the files of the dataset the store does not have, and
    ``missing`` what a file type derives and is not made yet: both by the
    path they would have in the archive.
    """

    entries: tuple[ManifestEntry, ...]
    absent: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()


def check_key(key) -> str:
    """``key`` as the store takes it: a relative POSIX path of plain
    segments, without '.', '..', backslashes or NUL."""
    if not isinstance(key, str) or not key or key.startswith("/"):
        raise StorageKeyError(f"Not a storage key: {key!r}")
    segments = key.rstrip("/").split("/")
    for segment in segments:
        if segment in ("", ".", "..") or "\\" in segment or "\0" in segment:
            raise StorageKeyError(f"Not a storage key: {key!r}")
    return "/".join(segments)


def sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksum_algorithm(checksum) -> str | None:
    """The algorithm a stored checksum was computed with, read off its
    shape: sha256 since version 2.0, md5 before it (DM-16). None for
    anything else (the seeds' "checksum3")."""
    value = (checksum or "").strip().lower()
    if len(value) in (32, 64) and all(c in "0123456789abcdef" for c in value):
        return "md5" if len(value) == 32 else "sha256"
    return None


def _stamp() -> str:
    return datetime.now(pytz.utc).strftime("%Y%m%dT%H%M%S%f")


# ── Backends ─────────────────────────────────────────────────────────────────


class StorageBackend:
    """What a store of files by key does. Keys go through check_key.

    A backend that keeps files elsewhere (S3) implements these. Its
    local_path answers None, local_file downloads the file to a temporary
    one, writing uploads what was written once the block ends, and send
    redirects to a signed address or streams the object.
    """

    def local_path(self, key: str) -> str | None:
        """The file on this machine's disk, None for a remote store."""
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError

    def size(self, key: str) -> int:
        raise NotImplementedError

    def modified(self, key: str) -> float:
        """When ``key`` (a file or a prefix) last changed, as a timestamp."""
        raise NotImplementedError

    def open(self, key: str):
        """``key`` open for reading, in binary."""
        raise NotImplementedError

    def put(self, key: str, source_path: str) -> None:
        """Place the local file ``source_path`` at ``key``. The source stays."""
        raise NotImplementedError

    def copy(self, source_key: str, key: str) -> None:
        """Place the bytes of ``source_key`` at ``key`` too, without copying
        them where the store can."""
        raise NotImplementedError

    def move(self, source_key: str, key: str) -> None:
        """Move a file, or every file under a prefix, to ``key``."""
        raise NotImplementedError

    def delete(self, key: str) -> None:
        """Delete a file, or every file under a prefix. Nothing there is no
        error."""
        raise NotImplementedError

    def keys(self, prefix: str):
        """Every file key under ``prefix``."""
        raise NotImplementedError

    def children(self, prefix: str) -> list[str]:
        """The names right under ``prefix``, files and folders alike."""
        raise NotImplementedError

    @contextmanager
    def local_file(self, key: str):
        """A path on this machine's disk to read ``key`` from."""
        raise NotImplementedError
        yield

    @contextmanager
    def writing(self, key: str):
        """A path to write ``key`` to. It becomes ``key`` when the block
        ends without an error, at once, and is thrown away if it raises."""
        raise NotImplementedError
        yield

    @contextmanager
    def temporary_dir(self):
        """A folder on this machine's disk for a moment's work, gone when the
        block ends. One the process leaves behind expires (sweep_temporaries)."""
        raise NotImplementedError
        yield

    def send(self, key: str, **kwargs):
        """The response that hands ``key`` to the client (send_file's
        arguments: mimetype, as_attachment, download_name)."""
        raise NotImplementedError


class LocalStorageBackend(StorageBackend):
    """The keys as files under a folder of this machine."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    def path(self, key: str) -> str:
        """Where ``key`` is, through safe_join: a key never leaves the root.
        "" is the root itself, for listing it."""
        if key == "":
            return self.root
        path = safe_join(self.root, *check_key(key).split("/"))
        if path is None:
            raise StorageKeyError(f"Not a storage key: {key!r}")
        return path

    def local_path(self, key):
        return self.path(key)

    def exists(self, key):
        return os.path.exists(self.path(key))

    def size(self, key):
        return os.path.getsize(self.path(key))

    def modified(self, key):
        return os.path.getmtime(self.path(key))

    def open(self, key):
        return open(self.path(key), "rb")

    def _beside(self, target: str) -> str:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        return f"{target}.{secrets.token_hex(4)}.part"

    def put(self, key, source_path):
        target = self.path(check_key(key))
        part = self._beside(target)
        try:
            if not self._inside(source_path):
                raise OSError("outside the store")
            # A file of the store itself (a staged upload, what a ZIP
            # unpacked to, the copy the migration mirrors in) is linked: the
            # same bytes under one more key. Anything else is copied, so the
            # store never shares a file with someone else's folder.
            os.link(source_path, part)
        except OSError:
            shutil.copyfile(source_path, part)
        try:
            os.replace(part, target)
        except OSError:
            os.remove(part)
            raise

    def _inside(self, path: str) -> bool:
        return os.path.realpath(path).startswith(os.path.realpath(self.root) + os.sep)

    def copy(self, source_key, key):
        self.put(key, self.path(source_key))

    def move(self, source_key, key):
        source = self.path(check_key(source_key))
        if not os.path.exists(source):
            return
        target = self.path(check_key(key))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        os.replace(source, target)

    def delete(self, key):
        path = self.path(check_key(key))
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)

    def keys(self, prefix):
        base = self.path(prefix)
        if os.path.isfile(base):
            yield prefix
            return
        for folder, _, files in os.walk(base):
            for name in sorted(files):
                yield os.path.relpath(os.path.join(folder, name), self.root).replace(
                    os.sep, "/"
                )

    def children(self, prefix):
        base = self.path(prefix)
        return sorted(os.listdir(base)) if os.path.isdir(base) else []

    @contextmanager
    def local_file(self, key):
        yield self.path(key)

    @contextmanager
    def writing(self, key):
        target = self.path(check_key(key))
        part = self._beside(target)
        try:
            yield part
            os.replace(part, target)
        finally:
            if os.path.exists(part):
                os.remove(part)

    @contextmanager
    def temporary_dir(self):
        # Inside the store, so what is unpacked there is linked, not copied,
        # to its key.
        parent = self.path(TEMPORARY)
        os.makedirs(parent, exist_ok=True)
        folder = tempfile.mkdtemp(prefix=f"{_stamp()}-", dir=parent)
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def send(self, key, **kwargs):
        return send_file(self.path(key), **kwargs)


BACKENDS = {"local": LocalStorageBackend}


def storage_root(config=None) -> str:
    """HUBFILE_STORAGE_ROOT, or the "hubfile" folder of the protected uploads."""
    if config is None and has_app_context():
        config = current_app.config
    configured = (config or {}).get("HUBFILE_STORAGE_ROOT") or os.getenv(
        "HUBFILE_STORAGE_ROOT", ""
    )
    return configured or os.path.join(protected_uploads_dir(), STORAGE_FOLDER)


def backend_for(config=None) -> StorageBackend:
    """The backend HUBFILE_STORAGE_BACKEND names."""
    if config is None and has_app_context():
        config = current_app.config
    name = (config or {}).get("HUBFILE_STORAGE_BACKEND") or "local"
    if name not in BACKENDS:
        raise ValueError(f"No storage backend called {name!r}: {', '.join(BACKENDS)}")
    return BACKENDS[name](storage_root(config))


# ── The layout of hubfile 0.4 and earlier ────────────────────────────────────


def dataset_dir(user_id: int, dataset_id: int) -> str:
    """A dataset's folder in the layout of hubfile 0.4, owner and all, one
    folder per format inside (uvl, glencoe, dimacs, splot).

    Only what is still there is read through it, until storage-migrate moves
    it to its keys; nothing new is written to it. The tests of the features
    stacked on top place their sample files there, which create_from_file
    stores under their keys.
    """
    return os.path.join(storage_root(), f"user_{user_id}", f"dataset_{dataset_id}")


def legacy_key(user_id, dataset_id) -> str:
    return f"user_{int(user_id)}/dataset_{int(dataset_id)}"


# ── After the commit, or the rollback ────────────────────────────────────────
#
# What a transaction does to the store waits on the session for it to end:
# the actions in _ON_COMMIT run once it commits, those in _ON_ROLLBACK if it
# rolls back, and the other list is dropped. A failure is logged, never
# raised: the database has already decided.

_ON_COMMIT = "splent_feature_hubfile.storage_on_commit"
_ON_ROLLBACK = "splent_feature_hubfile.storage_on_rollback"


def _session(session):
    return session if session is not None else db.session()


def on_commit(action, session=None) -> None:
    """Run ``action()`` once the transaction of ``session`` commits."""
    _session(session).info.setdefault(_ON_COMMIT, []).append(action)


def on_rollback(action, session=None) -> None:
    """Run ``action()`` if the transaction of ``session`` rolls back."""
    _session(session).info.setdefault(_ON_ROLLBACK, []).append(action)


def _run(actions) -> None:
    for action in actions:
        try:
            action()
        except Exception:  # noqa: BLE001 - the transaction has ended
            logger.exception("A storage action after the transaction failed")


def _after_commit(session):
    session.info.pop(_ON_ROLLBACK, None)
    _run(session.info.pop(_ON_COMMIT, ()))


def _after_rollback(session, previous_transaction):
    # Only when the outermost transaction is undone, not a savepoint in it.
    if previous_transaction.parent is None:
        session.info.pop(_ON_COMMIT, None)
        _run(session.info.pop(_ON_ROLLBACK, ()))


# On every session, those of the background tasks too, once however many
# apps are created.
for _name, _listener in (
    ("after_commit", _after_commit),
    ("after_soft_rollback", _after_rollback),
):
    if not event.contains(Session, _name, _listener):
        event.listen(Session, _name, _listener)


# ── The service ──────────────────────────────────────────────────────────────


class StorageService:
    """The hub's files, by key (see the module doc).

    Registered as StorageService, the name dataset asks the service locator
    for: dataset cannot import this feature, which stands on it. The
    features above (uvl, factlabel) import it.
    """

    def __init__(self, backend: StorageBackend | None = None):
        self.backend = backend or backend_for()

    # ── Keys ──

    @staticmethod
    def dataset_prefix(dataset_id: int) -> str:
        return f"{DATASETS}/{int(dataset_id)}"

    def source_key(self, dataset_id: int, hubfile_id: int, revision=None) -> str:
        """Where a file's content goes. A replaced content goes next to it,
        under a revision, so the one it replaces stays until the replacement
        commits."""
        key = f"{self.dataset_prefix(dataset_id)}/src/{int(hubfile_id)}"
        return f"{key}-{revision}" if revision else key

    def derived_prefix(self, hubfile) -> str:
        return f"{self.dataset_prefix(hubfile.dataset_id)}/derived/{int(hubfile.id)}"

    def derived_key(self, hubfile, fmt: str) -> str:
        return check_key(f"{self.derived_prefix(hubfile)}/{fmt}")

    @staticmethod
    def upload_prefix(upload_id: str) -> str:
        return check_key(f"{UPLOADS}/{upload_id}")

    def staged_key(self, upload_id: str, staged_id: int) -> str:
        return f"{self.upload_prefix(upload_id)}/{int(staged_id)}"

    # ── The layout of hubfile 0.4, for the rows still in it ──

    @staticmethod
    def legacy_source_key(hubfile, owner_id=None) -> str:
        owner = owner_id if owner_id is not None else hubfile.dataset.user_id
        segments = [legacy_key(owner, hubfile.dataset_id), LEGACY_SOURCE_FOLDER]
        if hubfile.directory_path:
            segments.extend(hubfile.directory_path.split("/"))
        segments.append(hubfile.name)
        return "/".join(segments)

    @staticmethod
    def legacy_derived_key(hubfile, fmt: str, extension: str, owner_id=None) -> str:
        owner = owner_id if owner_id is not None else hubfile.dataset.user_id
        segments = [legacy_key(owner, hubfile.dataset_id), fmt]
        if hubfile.directory_path:
            segments.extend(hubfile.directory_path.split("/"))
        segments.append(derived_name(hubfile.name, extension))
        return "/".join(segments)

    def key_of(self, hubfile) -> str:
        """Where the content of ``hubfile`` is: its key, or its place in the
        layout of hubfile 0.4 while it has none."""
        return hubfile.storage_key or self.legacy_source_key(hubfile)

    # ── Reading a file ──

    def local_path(self, hubfile) -> str | None:
        return self.backend.local_path(self.key_of(hubfile))

    def exists(self, hubfile) -> bool:
        try:
            return self.backend.exists(self.key_of(hubfile))
        except StorageKeyError:
            return False

    @contextmanager
    def local_file(self, hubfile):
        """A path to read ``hubfile`` from, with the file's extension: uvl
        and factlabel parse files by path, and some of their readers go by
        the extension, which a key does not carry. A link to the content,
        gone when the block ends."""
        with self._named(self.key_of(hubfile), hubfile.name) as path:
            yield path

    @contextmanager
    def _named(self, key: str, name: str):
        with self.backend.local_file(key) as path:
            extension = local_extension(name)
            if not extension or path.lower().endswith(extension):
                yield path
                return
            with self.backend.temporary_dir() as folder:
                named = os.path.join(folder, f"file{extension}")
                try:
                    os.link(path, named)
                except OSError:
                    shutil.copyfile(path, named)
                yield named

    # ── A readable copy, beside what was published ──
    #
    # A file published years ago may be one today's tools cannot read (a
    # model in a dialect its parser no longer takes). Its bytes are what its
    # DOI cites and stay the file's; a repaired copy, when someone made one,
    # is kept beside it as a derived artifact (READABLE), and what analyses
    # or shows the file reads that instead, saying so.

    def readable_key(self, hubfile) -> str | None:
        """The key of the repaired copy of ``hubfile``, or None without one."""
        key = self.derived_key(hubfile, READABLE)
        return key if self.backend.exists(key) else None

    def has_readable(self, hubfile) -> bool:
        return self.readable_key(hubfile) is not None

    @contextmanager
    def readable_file(self, hubfile):
        """A path to read ``hubfile`` from for an analysis: its repaired
        copy when it has one, its own content otherwise."""
        key = self.readable_key(hubfile) or self.key_of(hubfile)
        with self._named(key, hubfile.name) as path:
            yield path

    def read_readable_text(self, hubfile, encoding="utf-8") -> tuple[str, bool]:
        """(the text to show of ``hubfile``, whether it is its repaired
        copy rather than what was published)."""
        key = self.readable_key(hubfile)
        if key is None:
            return self.read_text(hubfile, encoding), False
        with self.backend.open(key) as handle:
            return handle.read().decode(encoding), True

    def put_readable(self, hubfile, source_path: str) -> None:
        """Keep the file at ``source_path`` as the repaired copy of
        ``hubfile``."""
        with self.writing_derived(hubfile, READABLE) as path:
            shutil.copyfile(source_path, path)

    def open(self, hubfile):
        return self.backend.open(self.key_of(hubfile))

    def read_text(self, hubfile, encoding="utf-8") -> str:
        with self.open(hubfile) as handle:
            return handle.read().decode(encoding)

    def send(self, hubfile, **kwargs):
        """The response that serves ``hubfile`` (send_file's arguments)."""
        kwargs.setdefault("download_name", hubfile.name)
        return self.backend.send(self.key_of(hubfile), **kwargs)

    # ── What is derived from a file ──

    def derived_location(self, hubfile, fmt: str, extension: str) -> str | None:
        """The key of the ``fmt`` artifact derived from ``hubfile``, or None
        while it has not been made. A file still in the layout of hubfile 0.4
        may have it there."""
        key = self.derived_key(hubfile, fmt)
        if self.backend.exists(key):
            return key
        if hubfile.storage_key is None:
            legacy = self.legacy_derived_key(hubfile, fmt, extension)
            if self.backend.exists(legacy):
                return legacy
        return None

    def has_derived(self, hubfile, fmt: str, extension: str) -> bool:
        return self.derived_location(hubfile, fmt, extension) is not None

    def send_derived(self, hubfile, fmt: str, extension: str, **kwargs):
        key = self.derived_location(hubfile, fmt, extension)
        if key is None:
            return None
        kwargs.setdefault("download_name", derived_name(hubfile.name, extension))
        return self.backend.send(key, **kwargs)

    @contextmanager
    def writing_derived(self, hubfile, fmt: str):
        """A path to write the ``fmt`` artifact of ``hubfile`` to, which
        replaces the one there once the block ends."""
        with self.backend.writing(self.derived_key(hubfile, fmt)) as path:
            yield path

    def discard_derived(self, hubfile, fmt: str, extension: str) -> bool:
        """Take the ``fmt`` artifact of ``hubfile`` away now, wherever it is
        (the layout of hubfile 0.4 included): the feature that derives it can
        no longer make it from the file as it reads it today, and what an
        earlier making left is not served in its place. Answers whether
        there was one."""
        keys = [self.derived_key(hubfile, fmt)]
        if hubfile.storage_key is None:
            keys.append(self.legacy_derived_key(hubfile, fmt, extension))
        found = [key for key in keys if self.backend.exists(key)]
        for key in found:
            self.backend.delete(key)
        return bool(found)

    # ── Placing files, inside a transaction ──

    def place(self, source_path: str, key: str, *, release_source=False, session=None):
        """Put the local file ``source_path`` at ``key`` now. A rollback of
        ``session`` takes it away again; with ``release_source`` the commit
        takes ``source_path`` away (it was staged for this)."""
        key = check_key(key)
        self.backend.put(key, source_path)
        on_rollback(lambda: self.backend.delete(key), session)
        if release_source:
            on_commit(lambda: _remove(source_path), session)

    def place_key(self, source_key: str, key: str, *, session=None):
        """Put the bytes of ``source_key`` at ``key`` now, and let go of
        ``source_key`` once ``session`` commits: a staged file reaching its
        dataset. A rollback takes ``key`` away and leaves ``source_key``."""
        key = check_key(key)
        self.backend.copy(source_key, key)
        on_rollback(lambda: self.backend.delete(key), session)
        on_commit(lambda: self.backend.delete(source_key), session)

    def copy_key(self, source_key: str, key: str, *, session=None):
        """Put the bytes of ``source_key`` at ``key`` too, now, and keep
        both: a file copied into another dataset. A rollback of ``session``
        takes ``key`` away."""
        key = check_key(key)
        self.backend.copy(source_key, key)
        on_rollback(lambda: self.backend.delete(key), session)

    def copy_derived(self, hubfile, copy, *, session=None) -> None:
        """Give ``copy`` what was derived from ``hubfile``, the file it is a
        copy of, under its own keys: the same content derives the same, so
        it is not made again. A rollback takes the copies away."""
        source = self.derived_prefix(hubfile)
        if not self.backend.exists(source):
            return
        target = self.derived_prefix(copy)
        for key in self.backend.keys(source):
            self.copy_key(key, f"{target}/{key[len(source) + 1 :]}", session=session)

    def delete_after_commit(self, key: str, session=None) -> None:
        on_commit(lambda: self.backend.delete(key), session)

    def delete_after_rollback(self, key: str, session=None) -> None:
        on_rollback(lambda: self.backend.delete(key), session)

    def discard_dataset(self, dataset, session=None) -> None:
        """Move the files of ``dataset`` to the trash once ``session``
        commits, a folder that says when and which dataset it was, and the
        folder hubfile 0.4 kept them in, if it is still there. A rollback
        leaves them where they are (DL-2)."""
        dataset_id, owner_id = dataset.id, dataset.user_id

        def to_trash():
            stamp = _stamp()
            self.backend.move(
                self.dataset_prefix(dataset_id),
                f"{TRASH}/{stamp}_dataset_{dataset_id}",
            )
            self.backend.move(
                legacy_key(owner_id, dataset_id),
                f"{TRASH}/{stamp}_user_{owner_id}_dataset_{dataset_id}",
            )

        on_commit(to_trash, session)

    def settle_dataset(self, dataset, session=None) -> None:
        """Move the files of ``dataset`` still in the layout of hubfile 0.4
        to their keys, in the caller's transaction, which a rollback undoes:
        before a transfer changes the owner that layout names (legacy.py)."""
        from splent_io.splent_feature_hubfile import legacy

        for hubfile in dataset.files():
            if hubfile.storage_key is None:
                legacy.settle(hubfile, dataset.user_id, self, session=session)

    def discard_file(self, hubfile, session=None) -> None:
        """Move a deleted file, and what is derived from it, to the trash
        once ``session`` commits."""
        keys = [hubfile.storage_key, self.derived_prefix(hubfile)]
        dataset_id = hubfile.dataset_id

        def to_trash():
            folder = f"{TRASH}/{_stamp()}_dataset_{dataset_id}"
            for key in keys:
                if key and self.backend.exists(key):
                    # datasets/<id>/src/<file> goes to <folder>/src/<file>.
                    self.backend.move(key, f"{folder}/{key.split('/', 2)[-1]}")

        on_commit(to_trash, session)

    # ── Archives ──

    def write_archive(self, archive, dataset, formats=None, prefix="") -> int:
        """Write the files of ``dataset`` to the open ZipFile ``archive``, as
        version 2.12 laid them out: ``<folder>/<relative path>`` for each file,
        ``uvl`` being the folder of a UVL model, and
        ``<format>/<folder of the file>/<name>.<extension>`` for each
        artifact derived from one (artifacts.py), under ``prefix``. Only the
        ``formats`` asked for, every one when None. Answers how many it wrote.

        The archive comes from the rows, not from walking a folder, so it
        holds what the dataset holds and nothing a crash left behind.
        """
        from splent_io.splent_feature_hubfile import artifacts

        written = 0
        hubfiles = dataset.files()
        if formats is None:
            # Every folder, those of a type the hub no longer takes too.
            formats = self.archive_formats()
            for hubfile in hubfiles:
                folder = artifacts.archive_folder(artifacts.type_of(hubfile))
                if folder not in formats:
                    formats.append(folder)
        for fmt in formats:
            for hubfile in hubfiles:
                kind = artifacts.type_of(hubfile)
                if fmt == artifacts.archive_folder(kind):
                    if not self.exists(hubfile):
                        logger.warning(
                            "[ARCHIVE] File %s of dataset %s is missing",
                            hubfile.id,
                            dataset.id,
                        )
                        continue
                    with self.local_file(hubfile) as path:
                        archive.write(path, f"{prefix}{fmt}/{hubfile.relative_path}")
                    written += 1
                    continue
                derived = artifacts.derived_format(fmt, kind)
                if derived is None:
                    continue
                key = self.derived_location(hubfile, fmt, derived.extension)
                if key is None:
                    continue
                folder = f"{hubfile.directory_path}/" if hubfile.directory_path else ""
                with self.backend.local_file(key) as path:
                    archive.write(
                        path,
                        f"{prefix}{fmt}/{folder}"
                        f"{derived_name(hubfile.name, derived.extension)}",
                    )
                written += 1
        return written

    def formats_of(self, dataset, sample: int = 200) -> set[str]:
        """The folders an archive of ``dataset`` would have something in now.

        A derived format counts once any file has it: some models can never
        be converted to it, so waiting for every one would keep it off for
        good. The first ``sample`` files answer, since a page asks this for
        several datasets and one can hold thousands of files.
        """
        from splent_io.splent_feature_hubfile import artifacts
        from splent_io.splent_feature_hubfile.models import Hubfile

        wanted = set(self.archive_formats())
        found: set[str] = set()
        hubfiles = (
            Hubfile.query.filter_by(dataset_id=dataset.id)
            .order_by(Hubfile.id)
            .limit(sample)
        )
        for hubfile in hubfiles:
            kind = artifacts.type_of(hubfile)
            found.add(artifacts.archive_folder(kind))
            for fmt in wanted - found:
                derived = artifacts.derived_format(fmt, kind)
                if derived and self.derived_location(hubfile, fmt, derived.extension):
                    found.add(fmt)
            if wanted <= found:
                break
        return found

    def manifest(self, dataset, derived=False) -> Manifest:
        """What a deposit of ``dataset`` holds (PB-7): each file of it, at
        ``<folder>/<relative path>`` as write_archive lays it out, and with
        ``derived`` what its type derives from it, at
        ``<format>/<folder of the file>/<name>.<extension>``.

        From the rows, never from walking a folder, and sorted by path, so
        it does not depend on the order of the rows or on what is on disk
        besides. A file the store does not have goes to ``absent``, and what
        is derived and not made yet (it is being made, or it could not be)
        to ``missing``: the caller decides whether to wait, or to go
        without.
        """
        from splent_io.splent_feature_hubfile import artifacts

        entries, absent, missing = [], [], []
        for hubfile in dataset.files():
            kind = artifacts.type_of(hubfile)
            path = f"{artifacts.archive_folder(kind)}/{hubfile.relative_path}"
            if not self.exists(hubfile):
                absent.append(path)
                continue
            entries.append(
                ManifestEntry(
                    path=path,
                    key=self.key_of(hubfile),
                    size=hubfile.size,
                    sha256=hubfile.content_sha256,
                )
            )
            if not derived:
                continue
            folder = f"{hubfile.directory_path}/" if hubfile.directory_path else ""
            for fmt in artifacts.derived_formats(kind):
                derived_path = (
                    f"{fmt.name}/{folder}{derived_name(hubfile.name, fmt.extension)}"
                )
                key = self.derived_location(hubfile, fmt.name, fmt.extension)
                if key is None:
                    missing.append(derived_path)
                else:
                    entries.append(ManifestEntry(path=derived_path, key=key))
        return Manifest(
            entries=tuple(sorted(entries, key=lambda entry: entry.path)),
            absent=tuple(sorted(absent)),
            missing=tuple(sorted(missing)),
        )

    def write_manifest(self, manifest: Manifest, path: str) -> None:
        """Write the archive of ``manifest`` to the local ``path``, whole or
        not at all: next to it first, then renamed onto it.

        The same manifest, with the same files behind its keys, makes the
        same bytes: its order, one time for every entry (ARCHIVE_TIME), the
        same permissions and the same compression.
        """
        part = f"{path}.{secrets.token_hex(4)}.part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
                for entry in manifest.entries:
                    info = zipfile.ZipInfo(entry.path, date_time=ARCHIVE_TIME)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    with (
                        self.backend.open(entry.key) as source,
                        archive.open(info, "w") as target,
                    ):
                        shutil.copyfileobj(source, target, CHUNK)
            os.replace(part, path)
        finally:
            if os.path.exists(part):
                os.remove(part)

    @staticmethod
    def original_formats() -> list[str]:
        """The folders of an archive that hold the files as uploaded, none of
        the derived formats (a ZIP of originals: dataset's dump)."""
        from splent_io.splent_feature_hubfile import artifacts

        return artifacts.original_folders()

    @staticmethod
    def archive_formats() -> list[str]:
        """The folders an archive of a dataset can hold: those of the file
        types, then the derived formats, in the order they were registered
        (uvl, glencoe, dimacs, splot on a hub of UVL models)."""
        from splent_io.splent_feature_hubfile import artifacts

        return artifacts.archive_formats()

    # ── Temporaries ──

    @contextmanager
    def temporary_dir(self):
        with self.backend.temporary_dir() as folder:
            yield folder

    def temporary_file(self, name: str) -> str:
        """A path for a file the caller removes once it is done with it (a
        ZIP being downloaded); one it leaves behind expires with the other
        temporaries."""
        folder = self.backend.local_path(TEMPORARY)
        os.makedirs(folder, exist_ok=True)
        return os.path.join(tempfile.mkdtemp(prefix=f"{_stamp()}-", dir=folder), name)

    def sweep_temporaries(self, max_age_seconds: int, dry_run=False) -> int:
        """Remove what ``tmp/`` holds that is older than ``max_age_seconds``:
        what a process left behind when it stopped half way."""
        removed = 0
        limit = time.time() - max_age_seconds
        for name in self.backend.children(TEMPORARY):
            key = f"{TEMPORARY}/{name}"
            if self.backend.modified(key) < limit:
                if not dry_run:
                    self.backend.delete(key)
                removed += 1
        return removed


def local_extension(name: str) -> str:
    """The extension of ``name``, lower case and of plain characters, for a
    file on disk (.uvl); "" when it has none of those."""
    _, dot, extension = (name or "").rpartition(".")
    extension = extension.lower()
    if not dot or not extension or len(extension) > 16 or not extension.isalnum():
        return ""
    return f".{extension}"


def derived_name(name: str, extension: str) -> str:
    """The name of what is derived from ``name``: its stem and ``extension``
    (model.uvl gives model.json)."""
    stem, dot, _ = name.rpartition(".")
    return f"{stem if dot else name}{extension}"


def _remove(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        os.remove(path)


__all__ = [
    "LocalStorageBackend",
    "Manifest",
    "ManifestEntry",
    "StorageBackend",
    "StorageKeyError",
    "StorageService",
    "backend_for",
    "check_key",
    "checksum_algorithm",
    "dataset_dir",
    "derived_name",
    "on_commit",
    "on_rollback",
    "sha256_of",
    "storage_root",
]
