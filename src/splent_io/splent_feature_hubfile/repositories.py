from datetime import datetime

import pytz
from splent_framework.db import db
from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import text

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.models import DataSet
from splent_io.splent_feature_hubfile.models import (
    Hubfile,
    HubfileAlias,
    HubfileDownloadRecord,
    HubfileViewRecord,
    UploadSession,
)
from splent_io.splent_feature_hubfile.web import signed_in_id

#: Whose record it is when the caller does not say (factlabel): whoever is
#: signed in.
SIGNED_IN = object()


class HubfileRepository(BaseRepository):
    def __init__(self):
        super().__init__(Hubfile)

    def get_owner_user_by_hubfile(self, hubfile: Hubfile) -> User:
        return (
            db.session.query(User)
            .join(DataSet, DataSet.user_id == User.id)
            .join(Hubfile, Hubfile.dataset_id == DataSet.id)
            .filter(Hubfile.id == hubfile.id)
            .first()
        )

    def get_dataset_by_hubfile(self, hubfile: Hubfile) -> DataSet:
        return db.session.get(DataSet, hubfile.dataset_id)

    def get_by_ids(self, ids: list[int]) -> list[Hubfile]:
        return self.model.query.filter(self.model.id.in_(ids)).all()

    def of_dataset(self, dataset_id: int, limit: int | None = None) -> list[Hubfile]:
        """The files of a dataset, the first ``limit`` of them when given."""
        return (
            self.model.query.filter_by(dataset_id=dataset_id)
            .order_by(self.model.id)
            .limit(limit)
            .all()
        )

    def with_key(self, dataset_id: int | None = None) -> list[Hubfile]:
        """The files that are under a key of the store, of one dataset or of
        every one."""
        query = self.model.query.filter(self.model.storage_key.isnot(None))
        if dataset_id is not None:
            query = query.filter(self.model.dataset_id == dataset_id)
        return query.order_by(self.model.dataset_id, self.model.id).all()

    def rows_with_owner(self, dataset_id: int | None, with_columns: bool) -> list:
        """The files with the account that owns each, in plain SQL, so it reads
        a database that does not have the columns of the storage yet:
        ``with_columns`` says whether it has."""
        keyed = ", h.storage_key, h.artifact_type" if with_columns else ""
        sql = (
            "SELECT h.id, h.dataset_id, d.user_id, h.name, h.directory_path, "
            f"h.checksum, h.size{keyed} FROM hubfiles h JOIN datasets d ON d.id = h.dataset_id"
        )
        params = {}
        if dataset_id is not None:
            sql += " WHERE h.dataset_id = :dataset_id"
            params["dataset_id"] = dataset_id
        sql += " ORDER BY h.dataset_id, h.id"
        return self.session.execute(text(sql), params).all()


class HubfileAliasRepository(BaseRepository):
    def __init__(self):
        super().__init__(HubfileAlias)

    def of_file(self, hubfile_id: int) -> list[HubfileAlias]:
        return (
            self.model.query.filter_by(hubfile_id=hubfile_id)
            .order_by(self.model.id)
            .all()
        )

    def of_dataset(self, dataset_id: int) -> list[HubfileAlias]:
        return (
            self.model.query.join(Hubfile, Hubfile.id == self.model.hubfile_id)
            .filter(Hubfile.dataset_id == dataset_id)
            .order_by(self.model.id)
            .all()
        )


class HubfileViewRecordRepository(BaseRepository):
    def __init__(self):
        super().__init__(HubfileViewRecord)

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str, user_id=SIGNED_IN):
        return self.model.query.filter_by(
            user_id=self._account(user_id),
            file_id=hubfile.id,
            view_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, hubfile: Hubfile, user_cookie: str, user_id=SIGNED_IN
    ) -> HubfileViewRecord:
        return self.create(
            user_id=self._account(user_id),
            file_id=hubfile.id,
            view_date=datetime.now(pytz.utc),
            view_cookie=user_cookie,
        )

    @staticmethod
    def _account(user_id) -> int | None:
        return signed_in_id() if user_id is SIGNED_IN else user_id

    def delete_of_files(self, hubfile_ids: list[int]) -> None:
        self.model.query.filter(self.model.file_id.in_(hubfile_ids)).delete(
            synchronize_session=False
        )


class HubfileDownloadRecordRepository(BaseRepository):
    def __init__(self):
        super().__init__(HubfileDownloadRecord)

    def the_record_exists(
        self, hubfile: Hubfile, user_cookie: str, user_id: int | None
    ):
        return self.model.query.filter_by(
            user_id=user_id,
            file_id=hubfile.id,
            download_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, hubfile: Hubfile, user_cookie: str, user_id: int | None
    ) -> HubfileDownloadRecord:
        return self.create(
            user_id=user_id,
            file_id=hubfile.id,
            download_date=datetime.now(pytz.utc),
            download_cookie=user_cookie,
        )

    def delete_of_files(self, hubfile_ids: list[int]) -> None:
        self.model.query.filter(self.model.file_id.in_(hubfile_ids)).delete(
            synchronize_session=False
        )


class UploadSessionRepository(BaseRepository):
    def __init__(self):
        super().__init__(UploadSession)

    def expired(self, now: datetime) -> list[UploadSession]:
        return self.model.query.filter(self.model.expires_at <= now).all()

    def expired_of(self, user_id: int, now: datetime) -> list[UploadSession]:
        return self.model.query.filter(
            self.model.user_id == user_id, self.model.expires_at <= now
        ).all()

    def every_id(self) -> set[str]:
        return {id for (id,) in self.session.query(self.model.id)}
