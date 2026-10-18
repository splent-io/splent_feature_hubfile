import os
import shutil

from splent_framework.seeders.BaseSeeder import BaseSeeder

from splent_io.splent_feature_dataset.models import DataSet, DSMetaData
from splent_io.splent_feature_hubfile.models import Hubfile

UVL_EXAMPLES = os.path.join(os.path.dirname(__file__), "uvl_examples")


class HubfileSeeder(BaseSeeder):
    """uvlhub's twelve sample UVL files, three per sample dataset.

    The datasets come from the dataset feature's seeder; featuremodel, when
    installed, gives each file its feature model.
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

        working_dir = os.getenv("WORKING_DIR", "")
        hubfiles = []
        for i in range(12):
            dataset = datasets[(i // 3) % len(datasets)]
            file_name = f"file{i + 1}.uvl"

            dest_folder = os.path.join(
                working_dir,
                "uploads",
                f"user_{dataset.user_id}",
                f"dataset_{dataset.id}",
                "uvl",
            )
            os.makedirs(dest_folder, exist_ok=True)
            dest_path = os.path.join(dest_folder, file_name)
            shutil.copy(os.path.join(UVL_EXAMPLES, file_name), dest_path)

            hubfiles.append(
                Hubfile(
                    name=file_name,
                    checksum=f"checksum{i + 1}",
                    size=os.path.getsize(dest_path),
                    dataset_id=dataset.id,
                )
            )

        self.seed(hubfiles)
