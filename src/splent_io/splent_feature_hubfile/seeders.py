import os

from splent_framework.db import db
from splent_framework.seeders.BaseSeeder import BaseSeeder

from splent_io.splent_feature_dataset.models import DataSet, DSMetaData
from splent_io.splent_feature_hubfile.services import HubfileService

UVL_EXAMPLES = os.path.join(os.path.dirname(__file__), "uvl_examples")


class HubfileSeeder(BaseSeeder):
    """uvlhub's twelve sample UVL files, three per sample dataset.

    The datasets come from the dataset feature's seeder; featuremodel, when
    installed, gives each file its feature model. Each file is stored as an
    upload stores one (HubfileService.store_file), under its key and with
    its checksum: uvlhub seeded "checksum1" and the like.
    """

    def run(self):
        datasets = (
            DataSet.query.join(DSMetaData)
            .filter(DSMetaData.dataset_doi.like("10.1234/dataset%"))
            .order_by(DataSet.id)
            .all()
        )
        if not datasets:
            raise Exception("Sample datasets not found. Please seed datasets first.")

        service = HubfileService()
        for i in range(12):
            dataset = datasets[(i // 3) % len(datasets)]
            service.store_file(
                dataset.id, os.path.join(UVL_EXAMPLES, f"file{i + 1}.uvl")
            )
        db.session.commit()
