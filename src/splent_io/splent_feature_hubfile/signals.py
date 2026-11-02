"""Signals for splent_feature_hubfile.

hubfile-created is sent once a new file of a dataset is stored, its row
written and its content at its key (HubfileService.store_file and
store_staged), with ``hubfile_id`` and ``path``, where it can be read on this
machine: the domain features (uvl's conversions, factlabel's metrics)
subscribe and do their processing, after the commit, and the hub never
imports them.

hubfile-viewed and hubfile-downloaded are sent once per new visitor (the
cookie decides), for whoever counts them (statistics).

hubfile listens to auth's user-deleting: the account's records of the files
it viewed and downloaded let go of it, and its uploads under way go (see
forget_the_account below).
"""

from splent_framework.signals.signal_utils import connect_signal, define_signal

hubfile_created = define_signal("hubfile-created", "splent_feature_hubfile")
hubfile_viewed = define_signal("hubfile-viewed", "splent_feature_hubfile")
hubfile_downloaded = define_signal("hubfile-downloaded", "splent_feature_hubfile")


@connect_signal("user-deleting", "splent_feature_hubfile")
def forget_the_account(sender, user, session, **kwargs):
    """Keep the account's visits and downloads of files counted, as a
    visitor's without account, as the account is deleted.

    Every record pointed at the account, and hubfile did not listen to
    user-deleting, so the database refused to delete an account that had
    ever opened or downloaded a file while signed in, and the accounts screen
    answered with AccountInUseError. The records let go of it through the
    session auth hands to user-deleting, in the same transaction as the
    account, so a refusal of anything else keeps them as they were. The files
    themselves belong to datasets, which dataset takes care of. Its uploads
    under way go, their files once the deletion commits.
    """
    from splent_io.splent_feature_hubfile.models import (
        HubfileDownloadRecord,
        HubfileViewRecord,
        UploadSession,
    )
    from splent_io.splent_feature_hubfile.storage import StorageService

    for model in (HubfileViewRecord, HubfileDownloadRecord):
        for record in session.query(model).filter_by(user_id=user.id):
            record.user_id = None

    storage = StorageService()
    for upload in session.query(UploadSession).filter_by(user_id=user.id):
        storage.delete_after_commit(storage.upload_prefix(upload.id), session)
        session.delete(upload)


# ── The search ───────────────────────────────────────────────────────────────
#
# A version published, edited or withdrawn can change which version its
# lineage shows, and so which files the search holds (search_sources.py).


@connect_signal("dataset-published", "splent_feature_hubfile")
def search_follows_a_publication(sender, dataset, **kwargs):
    from splent_io.splent_feature_hubfile.search_sources import index_files_of

    index_files_of(dataset)


@connect_signal("dataset-updated", "splent_feature_hubfile")
def search_follows_an_edit(sender, dataset, **kwargs):
    from splent_io.splent_feature_hubfile.search_sources import index_files_of

    index_files_of(dataset)


@connect_signal("dataset-withdrawn", "splent_feature_hubfile")
def search_follows_a_withdrawal(sender, dataset, **kwargs):
    from splent_io.splent_feature_hubfile.search_sources import index_files_of

    index_files_of(dataset)


@connect_signal("dataset-hidden-changed", "splent_feature_hubfile")
def search_follows_hiding(sender, dataset, **kwargs):
    from splent_io.splent_feature_hubfile.search_sources import index_files_of

    index_files_of(dataset)


@connect_signal("dataset-deleted", "splent_feature_hubfile")
def search_forgets_a_deletion(sender, dataset_id, **kwargs):
    from splent_io.splent_feature_hubfile.search_sources import forget_files_of

    forget_files_of(dataset_id)
