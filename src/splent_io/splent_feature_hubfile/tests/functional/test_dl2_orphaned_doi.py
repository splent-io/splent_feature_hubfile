"""DL-2 (P0): a file at a DOI left without its dataset is a 404.

Regression tests for 04-plancha-uvlhub3.md §4.5 DL-2, the part that is
hubfile's. dataset deleted published datasets within 30 days of their
creation and left their metadata behind, with its DOI and no dataset, and
the file pages of the DOI read through nothing: a 500. dataset no longer
deletes published datasets nor leaves the metadata of a deleted draft, and
these routes answer 404 for what earlier releases left.

A withdrawn dataset (dataset 0.4) is not served either: its file pages
answer gone, 410, or 451 when the law took it down, as its DOI does.
"""

import pytest


@pytest.mark.parametrize(
    "path",
    ["/doi/10.1234/gone/files/model.uvl", "/doi/10.1234/gone/files/raw/model.uvl"],
)
def test_a_file_at_a_doi_without_its_dataset_is_a_404(test_client, path):
    from splent_framework.db import db
    from splent_io.splent_feature_dataset.models import DSMetaData

    with test_client.application.app_context():
        db.session.add(
            DSMetaData(title="Gone", description="d", dataset_doi="10.1234/gone")
        )
        db.session.commit()

    assert test_client.get(path, follow_redirects=True).status_code == 404


@pytest.mark.parametrize(
    "code, status", [("other", 410), ("copyright", 451), ("personal_data", 451)]
)
@pytest.mark.parametrize(
    "path",
    ["/doi/10.1234/test1/files/model.uvl", "/doi/10.1234/test1/files/raw/model.uvl/"],
)
def test_a_file_of_a_withdrawn_dataset_is_gone(
    test_client, make_user, make_dataset, make_hubfile, path, code, status
):
    from splent_io.splent_feature_dataset.models import WithdrawalReason
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        make_hubfile(dataset)
        DataSetService().withdraw(dataset, "Taken down", code=WithdrawalReason(code))

    assert test_client.get(path).status_code == status
