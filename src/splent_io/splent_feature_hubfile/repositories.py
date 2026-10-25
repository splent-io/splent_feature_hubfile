from datetime import datetime

import pytz
from flask_login import current_user
from splent_framework.db import db
from splent_framework.repositories.BaseRepository import BaseRepository

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.models import DataSet
from splent_io.splent_feature_hubfile.models import (
    Hubfile,
    HubfileAlias,
    HubfileDownloadRecord,
    HubfileViewRecord,
)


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

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.model.query.filter_by(
            user_id=current_user.id if current_user.is_authenticated else None,
            file_id=hubfile.id,
            view_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, hubfile: Hubfile, user_cookie: str
    ) -> HubfileViewRecord:
        return self.create(
            user_id=current_user.id if current_user.is_authenticated else None,
            file_id=hubfile.id,
            view_date=datetime.now(pytz.utc),
            view_cookie=user_cookie,
        )


class HubfileDownloadRecordRepository(BaseRepository):
    def __init__(self):
        super().__init__(HubfileDownloadRecord)

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.model.query.filter_by(
            user_id=current_user.id if current_user.is_authenticated else None,
            file_id=hubfile.id,
            download_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, hubfile: Hubfile, user_cookie: str
    ) -> HubfileViewRecord:
        return self.create(
            user_id=current_user.id if current_user.is_authenticated else None,
            file_id=hubfile.id,
            download_date=datetime.now(pytz.utc),
            download_cookie=user_cookie,
        )
