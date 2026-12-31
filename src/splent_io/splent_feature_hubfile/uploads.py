"""Uploads under way, by upload_id (HF-4), and the checks each file passes
on its way in (HF-5).

The upload zone stages each file in its upload as soon as it is dropped:
the file is checked as its type asks (artifacts.py), a ZIP unpacked within
the limits of HF-2 and each file in it checked as well, and what passes is
stored under the upload's key (storage.py) with a row that says what it is.
A file that does not pass is refused there and then, with the reason, which
the zone shows on the file.

The dataset form sends the upload_id and the parts it keeps, and the
dataset takes those files and nothing else (ingest), in the transaction that
creates it: their content reaches the dataset's keys, and once it commits
the upload is gone. A rollback leaves the upload as it was, so the form can
be sent again. The API and the import by URL stage their file in an upload
of their own, in the same transaction, so a refusal leaves nothing behind.

No GET deletes anything. An upload lasts HUBFILE_UPLOAD_EXPIRY_HOURS after
its last file came; sweep() (``splent feature:hubfile uploads-cleanup``,
which a cron runs) removes the expired ones, with what they staged, and the
temporaries older than that.
"""

import logging
import os
import re
import secrets
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import pytz
from flask import current_app

from splent_framework.db import db

from splent_io.splent_feature_hubfile import artifacts
from splent_io.splent_feature_hubfile.models import Hubfile, StagedFile, UploadSession
from splent_io.splent_feature_hubfile.repositories import UploadSessionRepository
from splent_io.splent_feature_hubfile.storage import (
    UPLOADS,
    StorageService,
    sha256_of,
)

logger = logging.getLogger(__name__)

UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
PART_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# As long as the columns of Hubfile are.
NAME_MAX_LENGTH = Hubfile.name.type.length
DIRECTORY_MAX_LENGTH = Hubfile.directory_path.type.length
# The most refusals one answer lists; the rest are counted.
PROBLEMS_SHOWN = 10


#: How often ingest() tells its caller how far it is, in files.
PROGRESS_EVERY = 50


class UploadError(ValueError):
    """A file the hub does not take, or an upload that is not there, in
    words the person who sent it can read. ``status`` is the HTTP status the
    routes answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def new_upload_id() -> str:
    return secrets.token_hex(16)


def utcnow() -> datetime:
    """Now, in UTC, as the database keeps a DateTime: without its zone."""
    return datetime.now(pytz.utc).replace(tzinfo=None)


def clean_segment(value) -> str:
    """A file or folder name as the hub keeps it: Unicode in NFC, without
    the control and format characters that make a name lie or break a line,
    and without slashes, which would make it a path. The content is stored
    by key, so the name never reaches the disk and needs nothing else."""
    text = unicodedata.normalize("NFC", str(value or ""))
    text = "".join(
        character
        for character in text
        if unicodedata.category(character) not in {"Cc", "Cf", "Co", "Cs", "Cn"}
    )
    text = text.replace("/", "_").replace("\\", "_").strip()
    return "" if text in (".", "..") else text


def clean_directory(value) -> str:
    """A folder inside a dataset, as POSIX segments, "" for its root."""
    parts = [
        clean_segment(part) for part in str(value or "").replace("\\", "/").split("/")
    ]
    return "/".join(part for part in parts if part)


def _renamed(name: str, checksum: str) -> str:
    """``name`` with a piece of its checksum, for a second file at the same
    place with another content: model.uvl gives model_1a2b3c4d.uvl."""
    suffix = f"_{checksum[:8]}"
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    room = NAME_MAX_LENGTH - len(suffix) - len(dot + extension)
    return f"{stem[:room]}{suffix}{dot}{extension}"


def _limit_problems(problems: list[str]) -> str:
    shown = problems[:PROBLEMS_SHOWN]
    if len(problems) > PROBLEMS_SHOWN:
        shown.append(f"… and {len(problems) - PROBLEMS_SHOWN} more.")
    return "\n".join(shown)


def _accepted_text() -> str:
    """What the hub takes, for a refusal: ".uvl files, or a .zip of them"."""
    extensions = [e for kind in artifacts.artifact_types() for e in kind.extensions()]
    if not extensions:
        return "This hub takes no files."
    if "*" in extensions:
        return "This hub takes any file, or a .zip of them."
    return f"This hub takes {', '.join(extensions)} files, or a .zip of them."


class UploadSessionService:
    #: What a refusal raises, for the features that reach this service
    #: through the service locator and cannot import it (dataset).
    UploadError = UploadError

    def __init__(self):
        self.session = db.session
        self.repository = UploadSessionRepository()
        self.storage = StorageService()

    # ── What the upload zone asks, each one a transaction ──

    @contextmanager
    def _transaction(self):
        try:
            yield
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

    def receive(self, user, upload_id, part: str, file_storage):
        """Stage a file the zone sends in the upload ``upload_id`` of ``user``.
        Answers the upload and the staged files."""
        with self._transaction():
            upload = self.open(user, upload_id)
            staged = self.stage_stream(upload, part, file_storage)
        return upload, staged

    def receive_bytes(self, user, upload_id, part: str, filename: str, data: bytes):
        """As receive, for a file the hub fetched itself (GitHub)."""
        with self._transaction():
            upload = self.open(user, upload_id)
            staged = self.stage_bytes(upload, part, filename, data)
        return upload, staged

    def take_out(self, user, upload_id, part: str) -> None:
        with self._transaction():
            if not self.remove_part(self.owned(user, upload_id), part):
                raise UploadError("File not found", 404)

    def clear(self, user, upload_id) -> None:
        with self._transaction():
            self.discard(self.owned(user, upload_id))

    # ── Uploads ──

    @staticmethod
    def expiry() -> timedelta:
        hours = int(current_app.config.get("HUBFILE_UPLOAD_EXPIRY_HOURS") or 24)
        return timedelta(hours=max(hours, 1))

    def open(self, user, upload_id: str | None = None) -> UploadSession:
        """The upload ``upload_id`` of ``user``, made now if it is new.

        An id is the zone's own (upload_zone draws one) or a new one. Another
        account's upload is not there for this one (404), and an expired one
        is gone (410): its files may already have been swept. Opening an
        upload sweeps the account's expired ones.
        """
        if upload_id is not None and not UPLOAD_ID_RE.match(str(upload_id)):
            raise UploadError("The upload is not there.", 404)
        self._sweep_expired_of(user)
        upload = self.repository.get_by_id(upload_id) if upload_id else None
        if upload is not None:
            self._check_owner(upload, user)
            return upload
        upload = UploadSession(
            id=upload_id or new_upload_id(),
            user_id=user.id,
            expires_at=utcnow() + self.expiry(),
        )
        self.session.add(upload)
        self.session.flush()
        return upload

    def owned(self, user, upload_id) -> UploadSession:
        """The upload ``upload_id`` of ``user``, or UploadError."""
        if not upload_id or not UPLOAD_ID_RE.match(str(upload_id)):
            raise UploadError("The upload is not there.", 404)
        upload = self.repository.get_by_id(upload_id)
        if upload is None:
            raise UploadError(
                "The upload is not there: it may have expired. Reload the page "
                "and add the files again.",
                404,
            )
        self._check_owner(upload, user)
        return upload

    @staticmethod
    def _check_owner(upload: UploadSession, user) -> None:
        if upload.user_id != user.id:
            raise UploadError("The upload is not there.", 404)
        if upload.expires_at <= utcnow():
            raise UploadError(
                "The upload has expired. Reload the page and add the files again.",
                410,
            )

    def discard(self, upload: UploadSession) -> None:
        """Take the upload away: its rows now, its files once the
        transaction commits."""
        self.storage.delete_after_commit(self.storage.upload_prefix(upload.id))
        self.session.delete(upload)

    def remove_part(self, upload: UploadSession, part: str) -> int:
        """Take one part away (the zone's file removed), answering how many
        staged files went with it."""
        staged = [file for file in upload.files if file.part == part]
        for file in staged:
            self.storage.delete_after_commit(file.storage_key)
            self.session.delete(file)
        return len(staged)

    # ── Staging ──

    def stage_stream(self, upload: UploadSession, part: str, file_storage):
        """Stage a file the request carries (a FileStorage), its bytes counted
        as they are written, so one bigger than its type takes is refused
        with a 413 before the whole of it is on disk."""
        name = self._name_of(file_storage.filename)
        limit, what = self._limit_for(name)
        with self.storage.temporary_dir() as folder:
            path = os.path.join(folder, "upload")
            written = 0
            with open(path, "wb") as target:
                while chunk := file_storage.stream.read(64 * 1024):
                    written += len(chunk)
                    if limit is not None and written > limit:
                        raise UploadError(
                            f"{name} is more than the {artifacts.size_text(limit)} "
                            f"{what} may have.",
                            413,
                        )
                    target.write(chunk)
            return self.stage(upload, part, name, path)

    def stage_bytes(self, upload: UploadSession, part: str, filename: str, data: bytes):
        """Stage ``data`` as a file called ``filename`` (GitHub, an import, the
        API)."""
        name = self._name_of(filename)
        limit, what = self._limit_for(name)
        if limit is not None and len(data) > limit:
            raise UploadError(
                f"{name} is more than the {artifacts.size_text(limit)} {what} may have.",
                413,
            )
        with self.storage.temporary_dir() as folder:
            path = os.path.join(folder, "upload")
            with open(path, "wb") as target:
                target.write(data)
            return self.stage(upload, part, name, path)

    def stage(self, upload: UploadSession, part: str, filename: str, path: str):
        """Check the file at ``path``, called ``filename``, and stage what the
        hub takes of it in ``upload`` as ``part``: the file itself, or the
        files of a ZIP. A refusal stages nothing (UploadError).

        In the caller's transaction: a rollback takes back the rows and the
        files. Answers the staged files.
        """
        if not PART_RE.match(str(part or "")):
            raise UploadError("The file has no valid id.")
        if any(file.part == part for file in upload.files):
            raise UploadError("That file is in the upload already.")
        name = self._name_of(filename)

        if artifacts.is_archive(name):
            entries = self._unpack(name, path)
        else:
            kind = artifacts.type_for(name)
            if kind is None:
                raise UploadError(
                    f"{name} is not a file this hub takes. {_accepted_text()}"
                )
            entries = [("", name, path, kind)]

        problems = []
        checked = []
        for directory, entry_name, entry_path, kind in entries:
            size = os.path.getsize(entry_path)
            shown = f"{directory}/{entry_name}" if directory else entry_name
            if len(entry_name) > NAME_MAX_LENGTH:
                problems.append(
                    f"{shown}: the name is longer than the {NAME_MAX_LENGTH} "
                    "characters a file name may have."
                )
                continue
            if len(directory) > DIRECTORY_MAX_LENGTH:
                problems.append(
                    f"{shown}: the folder is longer than the {DIRECTORY_MAX_LENGTH} "
                    "characters it may have."
                )
                continue
            problems.extend(artifacts.validate_on_ingest(entry_path, shown, kind, size))
            checked.append((directory, entry_name, entry_path, kind, size))
        if problems:
            raise UploadError(_limit_problems(problems))

        staged = []
        for directory, entry_name, entry_path, kind, size in checked:
            file = StagedFile(
                upload_id=upload.id,
                part=part,
                name=entry_name,
                directory_path=directory,
                size=size,
                checksum=sha256_of(entry_path),
                artifact_type=kind.name,
            )
            self.session.add(file)
            self.session.flush()
            key = self.storage.staged_key(upload.id, file.id)
            self.storage.place(entry_path, key)
            file.storage_key = key
            staged.append(file)
        upload.expires_at = utcnow() + self.expiry()
        self.session.flush()
        return staged

    def _name_of(self, filename) -> str:
        name = clean_segment(os.path.basename(str(filename or "").replace("\\", "/")))
        if not name:
            raise UploadError("The file has no name.")
        return name

    @staticmethod
    def _limit_for(name: str):
        """The most bytes a file called ``name`` may have, and what it is,
        for the message: a ZIP's limit, its type's, or none."""
        if artifacts.is_archive(name):
            return (
                artifacts.size_in_bytes(current_app.config.get("HUBFILE_ZIP_MAX_SIZE")),
                "a ZIP",
            )
        kind = artifacts.type_for(name)
        if kind is None:
            return None, ""
        return kind.max_bytes(), f"a {kind.label}"

    def _unpack(self, name: str, path: str):
        """The files of the ZIP ``name`` the hub takes, as (folder, name,
        path, type), its own folders kept and a single folder wrapping them
        all dropped. The ZIP unpacks within HUBFILE_MAX_UNZIPPED_BYTES,
        HUBFILE_MAX_FILES and HUBFILE_MAX_ZIP_RATIO (HF-2)."""
        from splent_io.splent_feature_hubfile.services import (
            UploadIngestService,
            ZipLimitError,
        )

        ingest = UploadIngestService()
        folder = os.path.join(os.path.dirname(path), "unpacked")
        os.makedirs(folder, exist_ok=True)
        try:
            ingest._safe_extract_zip(path, folder)
        except ZipLimitError as exc:
            # The limits name the file they read, the temporary copy here.
            message = str(exc)
            temporary = Path(path).name
            if message.startswith(temporary):
                message = name + message[len(temporary) :]
            raise UploadError(message)
        except ValueError:
            raise UploadError(
                f"{name} could not be unpacked: a file in it would land outside it."
            )
        except Exception as exc:  # zipfile.BadZipFile, an unreadable member
            raise UploadError(f"{name} is not a ZIP that can be read ({exc}).")

        found = []
        for member in sorted(Path(folder).rglob("*")):
            if not member.is_file():
                continue
            kind = artifacts.type_for(member.name)
            if kind is None or artifacts.is_archive(member.name):
                continue
            directory = clean_directory(str(member.parent.relative_to(folder)))
            found.append((directory, clean_segment(member.name), str(member), kind))
        if not found:
            raise UploadError(
                f"{name} holds no file this hub takes. {_accepted_text()}"
            )

        wrapper = ingest._strip_common_root([directory for directory, *_ in found])
        if wrapper:
            found = [
                (directory[len(wrapper) :].lstrip("/"), entry, member, kind)
                for directory, entry, member, kind in found
            ]
        return found

    # ── The dataset takes them ──

    def manifest(self, user, upload_id, parts) -> tuple[UploadSession, list]:
        """The staged files of the parts the form names, in its order: what
        the dataset takes. UploadError when the upload is not this account's,
        or a part is not in it."""
        upload = self.owned(user, upload_id)
        by_part = {}
        for file in upload.files:
            by_part.setdefault(file.part, []).append(file)
        missing = [part for part in parts if part not in by_part]
        if missing:
            raise UploadError(
                "Some files of the form are not in the upload any more. Remove "
                "them and add them again."
            )
        return upload, [file for part in dict.fromkeys(parts) for file in by_part[part]]

    def ingest(
        self, dataset, upload: UploadSession | None, staged: list, progress=None
    ) -> list:
        """Give ``dataset`` the ``staged`` files, in the caller's transaction,
        and take the upload away with it.

        Each file is checked against the types again (the configuration may
        have changed since it was staged). Two files at the same place in the
        dataset are one when their content is, and the second is renamed with
        a piece of its checksum when it is not. Answers the new Hubfiles.
        ``progress(done, total)``, when given, hears how many files are in,
        every PROGRESS_EVERY files and at the end.
        """
        from splent_io.splent_feature_hubfile.services import HubfileService

        files = HubfileService()
        taken = {}
        hubfiles = []
        total = len(staged)
        for done, file in enumerate(staged):
            if progress is not None and done % PROGRESS_EVERY == 0:
                progress(done, total)
            kind = artifacts.get_type(file.artifact_type)
            if kind is None or not kind.takes(file.name):
                raise UploadError(f"{file.name} is not a file this hub takes any more.")
            name = file.name
            if (file.directory_path, name) in taken:
                if taken[(file.directory_path, name)] == file.checksum:
                    continue
                name = _renamed(file.name, file.checksum)
            taken[(file.directory_path, name)] = file.checksum
            hubfiles.append(files.store_staged(dataset.id, file, name=name))
        if progress is not None and total:
            progress(total, total)
        if upload is not None:
            self.discard(upload)
        return hubfiles

    # ── Expiry ──

    def _sweep_expired_of(self, user) -> None:
        for upload in self.repository.expired_of(user.id, utcnow()):
            self.discard(upload)

    def sweep(self, dry_run: bool = False) -> dict:
        """Remove the expired uploads with their files, the folders of the
        uploads that have no row any more, and the temporaries older than the
        expiry. Commits, unless ``dry_run``, which only counts."""
        now = utcnow()
        expired = self.repository.expired(now)
        report = {
            "uploads": len(expired),
            "staged_files": sum(len(upload.files) for upload in expired),
        }
        known = self.repository.every_id()
        cutoff = self.expiry().total_seconds()
        backend = self.storage.backend
        orphans = [
            name
            for name in backend.children(UPLOADS)
            if name not in known
            and backend.modified(f"{UPLOADS}/{name}") < time.time() - cutoff
        ]
        report["orphan_folders"] = len(orphans)
        report["temporaries"] = self.storage.sweep_temporaries(
            int(cutoff), dry_run=True
        )
        if dry_run:
            return report
        for upload in expired:
            self.discard(upload)
        self.session.commit()
        for name in orphans:
            backend.delete(f"{UPLOADS}/{name}")
        self.storage.sweep_temporaries(int(cutoff))
        return report
