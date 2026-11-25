import logging
import hashlib
import os
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import List, Tuple
from urllib.parse import quote, urlsplit

from flask import current_app, has_app_context, request
from flask_login import current_user
from splent_framework.services.BaseService import BaseService
from werkzeug.utils import secure_filename

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.models import DataSet
from splent_io.splent_feature_hubfile.config import zip_limits
from splent_io.splent_feature_hubfile.models import (
    Hubfile,
    HubfileDownloadRecord,
    HubfileViewRecord,
)
from splent_io.splent_feature_hubfile.repositories import (
    HubfileAliasRepository,
    HubfileDownloadRecordRepository,
    HubfileRepository,
    HubfileViewRecordRepository,
)
from splent_io.splent_feature_hubfile.signals import (
    hubfile_created,
    hubfile_downloaded,
    hubfile_viewed,
)
from splent_io.splent_feature_hubfile.storage import StorageService, sha256_of

UUID_PREFIX_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_"
)


def files_path(dataset) -> str | None:
    """Where the pages of the files of ``dataset`` are: under its landing.
    That is /doi/<doi>/files/ for a DOI (dataset's landing_path, the
    addresses version 2.12 froze, CO-1), and /records/<public_id>/files/ for an
    identifier of the hub's own, under the canonical landing (CO-5), which
    local_publication's is and hubfile serves whatever the provider. None
    for a draft, which has no landing: its owner reads its files at
    /datasets/unsynchronized/<id>/files/<file id>."""
    from splent_io.splent_feature_dataset.urls import landing_path, record_url

    if dataset is None or not dataset.is_synchronized():
        return None
    if dataset.has_doi():
        landing = landing_path(dataset)
    else:
        landing = urlsplit(record_url(dataset)).path
    return f"{landing.rstrip('/')}/files/"


class HubfileService(BaseService):
    def __init__(self):
        super().__init__(HubfileRepository())
        self.hubfile_view_record_repository = HubfileViewRecordRepository()
        self.hubfile_download_record_repository = HubfileDownloadRecordRepository()

    def get_owner_user_by_hubfile(self, hubfile: Hubfile) -> User:
        return self.repository.get_owner_user_by_hubfile(hubfile)

    def get_dataset_by_hubfile(self, hubfile: Hubfile) -> DataSet:
        return self.repository.get_dataset_by_hubfile(hubfile)

    def get_path_by_hubfile(self, hubfile: Hubfile) -> str:
        return StorageService().local_path(hubfile)

    def get_by_ids(self, ids: list[int]) -> list[Hubfile]:
        return self.repository.get_by_ids(ids)

    # ── The paths a file had (DM-10) ─────────────────────────────────────

    def was_named(self, hubfile: Hubfile, name: str) -> bool:
        """Whether ``hubfile`` was served as ``name`` before it was renamed
        (models.HubfileAlias), compared exactly, as its name is."""
        return any(
            alias.name == name for alias in HubfileAliasRepository().of_file(hubfile.id)
        )

    def renamed_from(self, dataset_id: int, path: str) -> Hubfile | None:
        """The file of dataset ``dataset_id`` that was served at ``path``,
        its relative path or its name then, before it was renamed; None when
        none was. The first alias wins, as the first file does."""
        for alias in HubfileAliasRepository().of_dataset(dataset_id):
            if path in (alias.relative_path, alias.name):
                return alias.hubfile
        return None

    def create_from_file(
        self, dataset_id: int, filepath: str, directory_path: str = "", **columns
    ) -> Hubfile:
        """Store the file at ``filepath`` as a file of dataset ``dataset_id``.

        The storage keeps a copy under the file's key (a hard link where it
        can), so ``filepath`` stays the caller's; a rollback takes the copy
        away again.

        Args:
            dataset_id (int): ID of the dataset (container) the file belongs to.
            filepath (str): Full path to the file.
            directory_path (str): POSIX relative folder of the file in the
                dataset ("" for the root).
            **columns: columns the features stacked on top add to Hubfile
                (uvl's ``feature_model_id``, say).

        Returns:
            Hubfile: The created instance.
        """
        if not os.path.isfile(filepath):
            raise FileNotFoundError(f"File not found: {filepath}")

        return self.store_file(
            dataset_id, filepath, directory_path=directory_path, **columns
        )

    def store_file(
        self,
        dataset_id: int,
        filepath: str,
        name: str | None = None,
        directory_path: str = "",
        artifact_type: str | None = None,
        release_source: bool = False,
        **columns,
    ) -> Hubfile:
        """Add the local file ``filepath`` to dataset ``dataset_id`` as
        ``name`` (its own name by default), in the caller's transaction.

        The row is written first, for its id, and the content placed under
        the key that id gives (storage.py), so a rollback takes both away;
        with ``release_source`` the commit takes ``filepath`` away (it was
        staged for this). The file type runs its handlers (uvl gives a UVL
        model its feature model), and hubfile-created announces it.
        """
        from splent_io.splent_feature_hubfile import artifacts

        name = name or os.path.basename(filepath)
        checksum = self._calculate_checksum(filepath)
        if artifact_type is None:
            kind = artifacts.type_for(name)
            artifact_type = kind.name if kind else artifacts.GENERIC
        hubfile = self.repository.create(
            commit=False,
            dataset_id=dataset_id,
            name=name,
            directory_path=directory_path,
            size=os.path.getsize(filepath),
            checksum=checksum,
            checksum_algo="sha256",
            content_sha256=checksum,
            artifact_type=artifact_type,
            storage_status="ok",
            **columns,
        )
        storage = StorageService()
        key = storage.source_key(dataset_id, hubfile.id)
        storage.place(filepath, key, release_source=release_source)
        hubfile.storage_key = key
        return self._announce(hubfile)

    def store_staged(self, dataset_id: int, staged, name: str | None = None):
        """Add a file staged for an upload (uploads.StagedFile) to dataset
        ``dataset_id``. Its content reaches the file's key now, and leaves
        the upload once the transaction commits."""
        hubfile = self.repository.create(
            commit=False,
            dataset_id=dataset_id,
            name=name or staged.name,
            directory_path=staged.directory_path,
            size=staged.size,
            checksum=staged.checksum,
            checksum_algo="sha256",
            content_sha256=staged.checksum,
            artifact_type=staged.artifact_type,
            storage_status="ok",
        )
        storage = StorageService()
        key = storage.source_key(dataset_id, hubfile.id)
        storage.place_key(staged.storage_key, key)
        hubfile.storage_key = key
        return self._announce(hubfile)

    def copy_into(self, dataset_id: int, hubfile: Hubfile) -> Hubfile:
        """Add a copy of ``hubfile`` to dataset ``dataset_id``, in the
        caller's transaction: the same name, folder, type and content, under
        a key of its own, and what is derived from it. The store copies the
        bytes without reading them where it can (a hard link on a local
        disk); a rollback takes the copy away. The file type runs its
        handlers as for any file that joins a dataset (uvl gives the copy a
        feature model of its own), and hubfile-created announces it.

        What dataset's new version starts from: every file of the version
        it comes from (DL-4).
        """
        copy = self.repository.create(
            commit=False,
            dataset_id=dataset_id,
            name=hubfile.name,
            directory_path=hubfile.directory_path,
            size=hubfile.size,
            checksum=hubfile.checksum,
            checksum_algo=hubfile.checksum_algo,
            content_sha256=hubfile.content_sha256,
            artifact_type=hubfile.artifact_type,
            storage_status="ok",
        )
        storage = StorageService()
        key = storage.source_key(dataset_id, copy.id)
        storage.copy_key(storage.key_of(hubfile), key)
        copy.storage_key = key
        storage.copy_derived(hubfile, copy)
        return self._announce(copy)

    def remove(self, hubfile: Hubfile) -> None:
        """Take ``hubfile`` out of its dataset, which stays, in the caller's
        transaction: what its type made of it on its way in (uvl's feature
        model, artifacts.register_removal_handler), its view and download
        records, and the row. Its content and what is derived from it go to
        the trash once the transaction commits (models.py); a rollback keeps
        them."""
        from splent_io.splent_feature_hubfile import artifacts

        artifacts.run_removal_handlers(hubfile)
        self.delete_records_of([hubfile.id])
        dataset = hubfile.dataset
        if dataset is not None and hubfile in dataset.hubfiles:
            # The dataset's hubfiles are delete-orphan: leaving the list
            # deletes the row.
            dataset.hubfiles.remove(hubfile)
        else:
            self.repository.session.delete(hubfile)
        self.repository.session.flush()

    def _announce(self, hubfile: Hubfile) -> Hubfile:
        """The file type's handlers, then hubfile-created, once the content
        is at its key: the domain features (uvl, factlabel) read it."""
        from splent_io.splent_feature_hubfile import artifacts

        artifacts.run_ingest_handlers(hubfile)
        self.repository.session.flush()
        hubfile_created.send(
            hubfile, hubfile_id=hubfile.id, path=StorageService().local_path(hubfile)
        )
        return hubfile

    def replace_content(self, hubfile: Hubfile, filepath: str) -> Hubfile:
        """Give ``hubfile`` the content of the local file ``filepath``, in the
        caller's transaction, once it has passed the checks of the file's
        type (UploadError otherwise).

        The new content goes under a key of its own, so the old one stays
        until the replacement commits and is trashed then; a rollback takes
        the new one away. What was derived from the old content goes with it
        when the replacement commits (PB-7): until the domain features redo
        their work (notify_changed), the file has nothing derived, rather
        than what was derived from another content, and a deposit made
        meanwhile waits for it or goes without it.
        """
        from splent_io.splent_feature_hubfile import artifacts
        from splent_io.splent_feature_hubfile.uploads import UploadError

        kind = artifacts.get_type(artifacts.type_of(hubfile))
        if kind is None or not kind.takes(hubfile.name):
            raise UploadError(f"{hubfile.name} is not a file this hub takes.")
        size = os.path.getsize(filepath)
        problems = artifacts.validate_on_ingest(filepath, hubfile.name, kind, size)
        if problems:
            raise UploadError("\n".join(problems))

        storage = StorageService()
        previous = hubfile.storage_key
        key = storage.source_key(hubfile.dataset_id, hubfile.id, uuid.uuid4().hex[:8])
        storage.place(filepath, key)
        if previous:
            storage.delete_after_commit(previous)
        storage.delete_after_commit(storage.derived_prefix(hubfile))
        checksum = self._calculate_checksum(filepath)
        hubfile.storage_key = key
        hubfile.storage_status = "ok"
        hubfile.size = size
        hubfile.checksum = checksum
        hubfile.checksum_algo = "sha256"
        hubfile.content_sha256 = checksum
        return hubfile

    @staticmethod
    def _calculate_checksum(filepath: str) -> str:
        """Compute the SHA256 hash of the file."""
        return sha256_of(filepath)

    def get_hubfile_url(self, hubfile: Hubfile) -> str | None:
        """The page of ``hubfile`` under its dataset's landing, or None for
        a file of a draft (files_path)."""
        path = files_path(self.get_dataset_by_hubfile(hubfile))
        return f"{path}{quote(hubfile.name)}" if path else None

    def calculate_checksum(self, filepath: str) -> str:
        return self._calculate_checksum(filepath)

    def delete_records_of(self, hubfile_ids: list[int]) -> None:
        """Drop the view and download records of these files, so the files
        themselves can go (the dataset feature deletes a whole dataset)."""
        if not hubfile_ids:
            return
        session = self.repository.session
        session.query(HubfileViewRecord).filter(
            HubfileViewRecord.file_id.in_(hubfile_ids)
        ).delete(synchronize_session=False)
        session.query(HubfileDownloadRecord).filter(
            HubfileDownloadRecord.file_id.in_(hubfile_ids)
        ).delete(synchronize_session=False)

    def notify_changed(self, hubfile: Hubfile) -> None:
        """Re-run the domain processing for a file whose content was replaced,
        as its creation did (uvl's formats, factlabel's label)."""
        hubfile_created.send(
            hubfile, hubfile_id=hubfile.id, path=StorageService().local_path(hubfile)
        )

    def clear_temp(self):
        """Wipe and recreate the current user's temp folder, where dataset 0.4
        and earlier staged an upload. Uploads are staged by upload_id now
        (uploads.py), and nothing of this feature writes there.

        Raises on I/O error; the route maps the outcome to an HTTP response."""
        temp_folder = current_user.temp_folder()
        if os.path.exists(temp_folder):
            shutil.rmtree(temp_folder, ignore_errors=True)
        os.makedirs(temp_folder, exist_ok=True)


class HubfileDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(HubfileDownloadRecordRepository())

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.repository.the_record_exists(hubfile, user_cookie)

    def create_new_record(self, hubfile: Hubfile, user_cookie: str) -> Hubfile:
        return self.repository.create_new_record(hubfile, user_cookie)

    def create_cookie(self, hubfile: Hubfile):
        user_cookie = request.cookies.get("file_download_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(
            hubfile=hubfile, user_cookie=user_cookie
        )

        if not existing_record:
            self.create_new_record(hubfile=hubfile, user_cookie=user_cookie)
            # The statistics listen for this signal rather than being counted here.
            hubfile_downloaded.send(current_app._get_current_object(), hubfile=hubfile)

        return user_cookie


class HubfileViewRecordService(BaseService):
    def __init__(self):
        super().__init__(HubfileViewRecordRepository())

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.repository.the_record_exists(
            hubfile=hubfile, user_cookie=user_cookie
        )

    def create_new_record(
        self, hubfile: Hubfile, user_cookie: str
    ) -> HubfileViewRecord:
        return self.repository.create_new_record(
            hubfile=hubfile, user_cookie=user_cookie
        )

    def create_cookie(self, hubfile: Hubfile) -> str:
        user_cookie = request.cookies.get("file_view_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing = self.the_record_exists(hubfile=hubfile, user_cookie=user_cookie)
        if not existing:
            self.create_new_record(hubfile=hubfile, user_cookie=user_cookie)
            # The statistics listen for this signal rather than being counted here.
            hubfile_viewed.send(current_app._get_current_object(), hubfile=hubfile)

        return user_cookie


# Members smaller than this are never judged by how much they grow: a short
# text file of repeated lines can compress a hundred times and be harmless.
RATIO_FLOOR = 1024 * 1024


class ZipLimitError(ValueError):
    """An uploaded ZIP that would unpack to more than the hub takes (HF-2)."""


class UploadIngestService:
    """
    Prepare the files of an upload for processing:
      - Extract zips safely.
      - Collect every file the hub takes (from zips and loose).
      - Stage them, keeping the folder structure found inside each zip.
    """

    def __init__(self, logger=None, max_bytes=None, max_files=None, max_ratio=None):
        self.logger = logger or logging.getLogger(__name__)
        self.limits = {
            "max_bytes": max_bytes,
            "max_files": max_files,
            "max_ratio": max_ratio,
        }

    def _strip_uuid_prefix(self, name: str) -> str:
        """Remove UUID_ prefixes from file names, if present."""
        return UUID_PREFIX_RE.sub("", name)

    # -------- utils -------- #

    def _limits(self) -> dict:
        """HUBFILE_MAX_UNZIPPED_BYTES, HUBFILE_MAX_FILES and
        HUBFILE_MAX_ZIP_RATIO: the app's inside one, else the environment's,
        and whatever this service was built with on top."""
        limits = zip_limits(current_app.config if has_app_context() else None)
        limits.update({k: v for k, v in self.limits.items() if v is not None})
        return limits

    def _safe_extract_zip(self, zip_path: str, dest_dir: str, budget=None) -> None:
        """Extract while preventing path traversal and ZIP bombs.

        ``budget`` holds the bytes and files the upload may still unpack to
        (``bytes``, ``files``), shared by every ZIP of one upload, and
        ``ratio``. The members are counted before anything is written, and
        the bytes as they are written, whatever the headers claim: a ZIP
        that would go past either, or a large member that grows more than
        ``ratio`` times, is refused with ZipLimitError (HF-2).
        """
        if budget is None:
            limits = self._limits()
            budget = {
                "bytes": limits["max_bytes"],
                "files": limits["max_files"],
                "ratio": limits["max_ratio"],
            }
        name = Path(zip_path).name
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = [member for member in zf.infolist() if not member.is_dir()]
            if len(members) > budget["files"]:
                raise ZipLimitError(
                    f"{name} holds {len(members)} files, more than an upload "
                    f"may unpack ({budget['files']} at most)."
                )
            for member in members:
                if member.file_size > RATIO_FLOOR and member.file_size > budget[
                    "ratio"
                ] * max(member.compress_size, 1):
                    raise ZipLimitError(
                        f"{name} looks like a ZIP bomb: {member.filename} grows "
                        f"from {member.compress_size} to {member.file_size} bytes."
                    )
            if sum(member.file_size for member in members) > budget["bytes"]:
                raise ZipLimitError(
                    f"{name} unpacks to more than an upload may hold "
                    f"({budget['bytes']} bytes at most)."
                )
            for member in members:
                # Normalize and reject absolute or .. paths.
                member_path = Path(member.filename)
                target_path = Path(dest_dir) / member_path
                # Containment check.
                target_path_resolved = target_path.resolve()
                if not str(target_path_resolved).startswith(
                    str(Path(dest_dir).resolve())
                ):
                    raise ValueError(
                        f"[INGEST] Zip slip detected in {zip_path}: {member.filename}"
                    )
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, open(target_path, "wb") as dst:
                    # Counted as written: a header can claim less than the
                    # member unpacks to.
                    while chunk := src.read(64 * 1024):
                        budget["bytes"] -= len(chunk)
                        if budget["bytes"] < 0:
                            raise ZipLimitError(
                                f"{name} unpacks to more than an upload may hold."
                            )
                        dst.write(chunk)
                budget["files"] -= 1

    def _unique_dest(self, dest_dir: str, filename: str) -> str:
        """Produce a unique name if the target already exists."""
        base = Path(filename).stem
        ext = Path(filename).suffix
        candidate = Path(dest_dir) / f"{base}{ext}"
        i = 1
        while candidate.exists():
            candidate = Path(dest_dir) / f"{base} ({i}){ext}"
            i += 1
        return str(candidate)

    @staticmethod
    def _sanitize_rel_dir(rel_dir: str) -> str:
        """Normalize a relative folder to a safe POSIX path with no leading/
        trailing slash and no ``.``/``..`` segments. Returns "" for the root."""
        parts = []
        for segment in Path(rel_dir).as_posix().split("/"):
            segment = segment.strip()
            if not segment or segment in (".", ".."):
                continue
            parts.append(secure_filename(segment) or "folder")
        return "/".join(parts)

    @staticmethod
    def _strip_common_root(rel_dirs: List[str]) -> str | None:
        """If every file in a zip lives under the same single wrapper folder
        (the common "I zipped the folder, not its contents" case), return that
        folder so the caller can drop it. Otherwise return None."""
        firsts = {d.split("/", 1)[0] for d in rel_dirs if d}
        if len(firsts) == 1 and all(d for d in rel_dirs):
            return firsts.pop()
        return None

    # -------- public -------- #

    def prepare_files(self, temp_root: str, takes=None) -> Tuple[str, List[str]]:
        """Stage every uploaded file the hub takes under ``_stage``,
        preserving the folder structure found inside uploaded ZIPs. Loose
        (individually attached) files land at the stage root.

        ``takes(name)`` says whether the hub takes a file; by default, when
        one of its file types does (artifacts.py), whatever the case of the
        extension (UV-2)."""
        if takes is None:
            from splent_io.splent_feature_hubfile import artifacts

            def takes(name):
                return artifacts.type_for(name) is not None

        stage_dir = str(Path(temp_root) / "_stage")
        extract_root = str(Path(temp_root) / "_extracted_zips")

        # Previous cleanup.
        shutil.rmtree(stage_dir, ignore_errors=True)
        shutil.rmtree(extract_root, ignore_errors=True)
        Path(stage_dir).mkdir(parents=True, exist_ok=True)
        Path(extract_root).mkdir(parents=True, exist_ok=True)

        def file_hash(path: Path) -> str:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    h.update(chunk)
            return h.hexdigest()

        # (relative_dir, source_path) pairs.
        sources: List[Tuple[str, Path]] = []

        # 1) Loose files sitting directly in temp_root -> dataset root.
        for p in Path(temp_root).rglob("*"):
            if not (p.is_file() and takes(p.name)):
                continue
            if str(p).startswith(extract_root) or str(p).startswith(stage_dir):
                continue
            sources.append(("", p))

        # 2) Every ZIP, keeping its internal folders. The ZIPs of one upload
        # share one budget of bytes and files.
        zip_paths = [str(p) for p in Path(temp_root).glob("*.zip")]
        self.logger.info(f"[INGEST] Zips detected: {len(zip_paths)}")
        limits = self._limits()
        budget = {
            "bytes": limits["max_bytes"],
            "files": limits["max_files"],
            "ratio": limits["max_ratio"],
        }
        for zp in zip_paths:
            subdir = Path(extract_root) / f"{Path(zp).stem}_{uuid.uuid4().hex[:8]}"
            subdir.mkdir(parents=True, exist_ok=True)
            try:
                self._safe_extract_zip(zp, str(subdir), budget)
            except ZipLimitError:
                shutil.rmtree(extract_root, ignore_errors=True)
                raise

            zipped = [p for p in subdir.rglob("*") if p.is_file() and takes(p.name)]
            rel_dirs = [
                self._sanitize_rel_dir(str(p.parent.relative_to(subdir)))
                for p in zipped
            ]
            wrapper = self._strip_common_root(rel_dirs)
            for p, rel_dir in zip(zipped, rel_dirs):
                if wrapper and (
                    rel_dir == wrapper or rel_dir.startswith(wrapper + "/")
                ):
                    rel_dir = rel_dir[len(wrapper) :].lstrip("/")
                sources.append((rel_dir, p))
            self.logger.info(
                f"[INGEST] Extracted {zp}: {len(zipped)} files (wrapper={wrapper})"
            )

        # 3) Deduplicate by (relative_path, hash) and stage keeping the folders.
        seen = set()
        staged_paths: List[str] = []

        for rel_dir, src in sources:
            h = file_hash(src)
            dest_name = self._strip_uuid_prefix(src.name)
            dedup_key = (rel_dir, dest_name, h)
            if dedup_key in seen:
                self.logger.info(f"[INGEST] Duplicate ignored: {rel_dir}/{src.name}")
                continue
            seen.add(dedup_key)

            dest_folder = Path(stage_dir) / rel_dir if rel_dir else Path(stage_dir)
            dest_folder.mkdir(parents=True, exist_ok=True)

            # Only disambiguate a name clash inside the SAME folder.
            if (dest_folder / dest_name).exists():
                dest_name = f"{Path(dest_name).stem}_{h[:8]}{Path(dest_name).suffix}"

            dest = dest_folder / dest_name
            shutil.copy2(src, dest)
            staged_paths.append(str(dest))

        if not staged_paths:
            raise ValueError(
                "No file this hub takes was found in the uploaded zips and loose files."
            )

        self.logger.info(
            f"[INGEST] Files in staging: {len(staged_paths)} (dir: {stage_dir})"
        )
        return stage_dir, sorted(staged_paths)
