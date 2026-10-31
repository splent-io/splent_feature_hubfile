import logging
from datetime import datetime

import pytz
from flask import url_for
from sqlalchemy import event
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import object_session
from splent_framework.db import db

logger = logging.getLogger(__name__)


class Hubfile(db.Model):
    """A file of a dataset. Same table as uvlhub's.

    uvlhub's ``feature_model_id`` is not declared here: the uvl feature,
    stacked on top, adds it (one feature model per UVL file).
    """

    __tablename__ = "hubfiles"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    # Relative folder (POSIX, no leading/trailing slash) of this file inside the
    # dataset's "uvl" tree. Empty string means the dataset root.
    directory_path = db.Column(
        db.String(255), nullable=False, default="", server_default=""
    )
    checksum = db.Column(db.String(120), nullable=False)
    size = db.Column(db.Integer, nullable=False)
    # Where the content is in the storage (storage.py), a key that names
    # neither the owner nor the file. None for a file still in the layout of
    # hubfile 0.4, read from there until storage-migrate moves it.
    storage_key = db.Column(db.String(255))
    # What storage-migrate found when it moved the file: ok, missing (no file
    # where the row said), mismatch (its size or checksum is not the row's),
    # unverified (a checksum of no known algorithm, as the seeds') or conflict
    # (another file at its key). ok for a file stored since.
    storage_status = db.Column(db.String(16))
    # The algorithm of ``checksum``: sha256, or md5 for the rows uvlhub wrote
    # before 2.0 (DM-16). content_sha256 is the sha256 of the content
    # whatever ``checksum`` is, computed when the content is stored.
    checksum_algo = db.Column(db.String(16))
    content_sha256 = db.Column(db.String(64))
    # The kind of file it is (artifacts.py): uvl, or file for any file.
    artifact_type = db.Column(db.String(32))
    # A hubfile belongs to its dataset (the container) directly.
    dataset_id = db.Column(
        db.Integer, db.ForeignKey("datasets.id"), nullable=False, index=True
    )

    # DataSet.hubfiles is what dataset.files() reads.
    dataset = db.relationship(
        "DataSet",
        backref=db.backref(
            "hubfiles",
            lazy=True,
            cascade="all, delete-orphan",
            order_by="Hubfile.id",
        ),
    )

    def get_formatted_size(self):
        from splent_io.splent_feature_dataset.services import SizeService

        return SizeService().get_human_readable_size(self.size)

    def get_owner_user(self):
        from splent_io.splent_feature_hubfile.services import HubfileService

        return HubfileService().get_owner_user_by_hubfile(self)

    def get_dataset(self):
        from splent_io.splent_feature_hubfile.services import HubfileService

        return HubfileService().get_dataset_by_hubfile(self)

    def get_path(self) -> str:
        from splent_io.splent_feature_hubfile.services import HubfileService

        return HubfileService().get_path_by_hubfile(self)

    def get_url(self) -> str:
        from splent_io.splent_feature_hubfile.services import HubfileService

        return HubfileService().get_hubfile_url(self)

    @property
    def relative_path(self) -> str:
        """Path of the file relative to the dataset's format folder,
        e.g. "subsystems/auth/model.uvl" (or just "model.uvl" at the root)."""
        return (
            f"{self.directory_path}/{self.name}" if self.directory_path else self.name
        )

    def get_full_path(self) -> str:
        """Where the content is on this machine's disk, from the storage.
        Readers ask the storage instead (StorageService.open, local_file,
        send), which a remote store answers as well."""
        from splent_io.splent_feature_hubfile.storage import StorageService

        return StorageService().local_path(self)

    def public_raw_url(self) -> str:
        """Build the public, percent-encoded raw URL for this file (https outside
        local). Generic: any consumer (e.g. UVL-domain tool URLs) can build on it.
        """
        from urllib.parse import quote

        raw_url = url_for(
            "hubfile.raw_file", file_id=self.id, filename=self.name, _external=True
        )
        if "localhost" not in raw_url and "127.0.0.1" not in raw_url:
            raw_url = raw_url.replace("http://", "https://", 1)
        # Percent-encode before injecting into another URL's query string,
        # otherwise a filename containing "&", "#" or "?" would corrupt the
        # outer URL. `safe=""` means even "/" and ":" get encoded — the
        # consumer URL-decodes the value before fetching.
        return quote(raw_url, safe="")

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "checksum": self.checksum,
            "size_in_bytes": self.size,
            "size_in_human_format": self.get_formatted_size(),
            "url": url_for("hubfile.download_file", file_id=self.id, _external=True),
        }

    def __repr__(self):
        return f"<Hubfile id={self.id}, name={self.name}>"


def exact_text(length: int):
    """A string column compared byte for byte: utf8mb4_bin on MariaDB and
    MySQL, whatever collation the table was created with, as a file's name
    is compared where it is served. SQLite compares bytes anyway."""
    return db.String(length).with_variant(
        mysql.VARCHAR(length, charset="utf8mb4", collation="utf8mb4_bin"),
        "mysql",
        "mariadb",
    )


class HubfileAlias(db.Model):
    """A path a file was served under before it was renamed (DM-10): the
    folder and the name it had in its dataset.

    Its old addresses, /hubfiles/raw/<id>/<old name> and those of the
    dataset's DOI, answer with a permanent redirect (308) to the current
    one instead of a 400 or a 404 (routes.py). A path a file of the
    dataset has now is that file's, whatever an alias says. Gone with its
    file.
    """

    __tablename__ = "hubfile_alias"
    # Also the index the foreign key and every lookup by file stand on.
    __table_args__ = (
        db.UniqueConstraint(
            "hubfile_id", "directory_path", "name", name="uq_hubfile_alias_path"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    hubfile_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "hubfiles.id",
            ondelete="CASCADE",
            name="fk_hubfile_alias_hubfile_id_hubfiles",
        ),
        nullable=False,
    )
    # As Hubfile has them: the folder inside the dataset ("" at its root)
    # and the name.
    directory_path = db.Column(
        exact_text(255), nullable=False, default="", server_default=""
    )
    name = db.Column(exact_text(120), nullable=False)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )

    hubfile = db.relationship(
        "Hubfile",
        backref=db.backref(
            "aliases",
            lazy=True,
            cascade="all, delete-orphan",
            passive_deletes=True,
        ),
    )

    @property
    def relative_path(self) -> str:
        return (
            f"{self.directory_path}/{self.name}" if self.directory_path else self.name
        )

    def __repr__(self):
        return f"<HubfileAlias hubfile_id={self.hubfile_id} {self.relative_path}>"


class HubfileViewRecord(db.Model):
    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    __tablename__ = "hubfile_view_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    file_id = db.Column(db.Integer, db.ForeignKey("hubfiles.id"), nullable=False)
    view_date = db.Column(db.DateTime, default=lambda: datetime.now(pytz.utc))
    view_cookie = db.Column(db.String(36))

    def __repr__(self):
        return f"<HubfileViewRecord id={self.id} file_id={self.file_id}>"


class HubfileDownloadRecord(db.Model):
    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    __tablename__ = "hubfile_download_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    file_id = db.Column(db.Integer, db.ForeignKey("hubfiles.id"), nullable=False)
    download_date = db.Column(
        db.DateTime, default=lambda: datetime.now(pytz.utc), nullable=False
    )
    download_cookie = db.Column(db.String(36), nullable=False)

    def __repr__(self):
        return f"<HubfileDownloadRecord id={self.id} file_id={self.file_id} date={self.download_date}>"


class UploadSession(db.Model):
    """An upload under way: the files staged for a dataset that does not
    exist yet (HF-4). Its id is the upload_id the upload zone and the form
    carry, so two uploads of one account, in two tabs, keep apart, and the
    dataset takes only the files its form names.

    It lasts HUBFILE_UPLOAD_EXPIRY_HOURS after its last file came, and is
    swept after that (uploads.py).
    """

    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    __tablename__ = "upload_session"

    id = db.Column(db.String(32), primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "user.id", ondelete="CASCADE", name="fk_upload_session_user_id_user"
        ),
        nullable=False,
        index=True,
    )
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )
    expires_at = db.Column(db.DateTime, nullable=False, index=True)

    files = db.relationship(
        "StagedFile",
        backref="upload",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="StagedFile.id",
    )

    def __repr__(self):
        return f"<UploadSession id={self.id} user_id={self.user_id}>"


class StagedFile(db.Model):
    """A file of an upload under way, already checked as its type asks, and
    stored under the upload's key until a dataset takes it.

    ``part`` is the file the zone sent it in: one for a file on its own, the
    same one for every file of a ZIP. The form names the parts it keeps.
    """

    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    __tablename__ = "staged_file"

    id = db.Column(db.Integer, primary_key=True)
    upload_id = db.Column(
        db.String(32),
        db.ForeignKey(
            "upload_session.id",
            ondelete="CASCADE",
            name="fk_staged_file_upload_id_upload_session",
        ),
        nullable=False,
        index=True,
    )
    part = db.Column(db.String(64), nullable=False)
    # As Hubfile has them, so the dataset takes them as they are.
    name = db.Column(db.String(120), nullable=False)
    directory_path = db.Column(
        db.String(255), nullable=False, default="", server_default=""
    )
    size = db.Column(db.Integer, nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    artifact_type = db.Column(db.String(32), nullable=False)
    storage_key = db.Column(db.String(255))
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )

    @property
    def relative_path(self) -> str:
        return (
            f"{self.directory_path}/{self.name}" if self.directory_path else self.name
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "relative_path": self.relative_path,
            "size": self.size,
            "type": self.artifact_type,
        }

    def __repr__(self):
        return (
            f"<StagedFile id={self.id} upload_id={self.upload_id} {self.relative_path}>"
        )


@event.listens_for(Hubfile, "after_delete")
def _trash_the_content(mapper, connection, target):
    """However a file goes (its dataset deleted, purged, a draft of an
    account that goes), its content and what is derived from it go to the
    trash once the deletion commits."""
    from splent_io.splent_feature_hubfile.storage import StorageService

    StorageService().discard_file(target, object_session(target))
