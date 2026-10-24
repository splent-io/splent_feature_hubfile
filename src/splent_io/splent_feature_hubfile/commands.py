"""CLI commands contributed by splent_feature_hubfile.

Exposed under the ``feature:hubfile`` group::

    splent feature:hubfile storage-migrate [--dry-run] [--dataset ID] [--source DIR] [--link] [--reverse] [-v]
    splent feature:hubfile uploads-cleanup [--dry-run]

storage-migrate moves the files of the layout of hubfile 0.4 to their keys
(legacy.py has the two layouts). It goes a dataset at a time and commits
each one, so it can stop and run again, and --dry-run says what it would do
without touching a file or a row: run it before the migrations of this
release too, on a database that does not have the columns yet.

uploads-cleanup removes the uploads under way that expired, with their
files, and the temporaries older than HUBFILE_UPLOAD_EXPIRY_HOURS. Nothing
else does it on a schedule: run it from cron, every hour say::

    0 * * * * docker exec <web container> bash -lc 'cd /workspace && splent feature:hubfile uploads-cleanup'
"""

from collections import Counter

import click
import sqlalchemy as sa
from flask import current_app

from splent_framework.db import db


def _has_storage_columns() -> bool:
    columns = {
        column["name"] for column in sa.inspect(db.engine).get_columns("hubfiles")
    }
    return "storage_key" in columns


def _rows(dataset_id, with_columns: bool):
    """The files to look at, with their owner, read with plain SQL so a dry
    run works on a database that predates the columns."""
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
    return db.session.execute(sa.text(sql), params).all()


@click.command("storage-migrate")
@click.option("--dry-run", is_flag=True, help="Say what would move, and move nothing.")
@click.option(
    "--dataset", "dataset_id", type=int, default=None, help="Only this dataset."
)
@click.option(
    "--source",
    default=None,
    help="Read the old layout from this folder (a mirror of it) instead of the store.",
)
@click.option(
    "--link",
    is_flag=True,
    help="With --source, hard link the files in instead of copying them.",
)
@click.option(
    "--reverse",
    is_flag=True,
    help="Take every file back to the old layout, before going back to hubfile 0.4.",
)
@click.option("-v", "--verbose", is_flag=True, help="One line per file.")
def storage_migrate(dry_run, dataset_id, source, link, reverse, verbose):
    """Move the files of the old layout (user_<owner>/dataset_<id>/...) to their keys."""
    from splent_io.splent_feature_hubfile import legacy
    from splent_io.splent_feature_hubfile.storage import StorageService, storage_root

    storage = StorageService()
    with_columns = _has_storage_columns()
    click.echo(f"Store: {storage_root()}" + (f", reading {source}" if source else ""))
    if not with_columns and not dry_run:
        raise click.ClickException(
            "The hubfiles table has no storage_key yet: run this release's "
            "migrations first (splent db:upgrade), or --dry-run."
        )

    if reverse:
        _reverse(storage, dataset_id, dry_run, verbose)
        return

    counts = Counter()
    accounted = set()
    rows = _rows(dataset_id, with_columns)
    for row in rows:
        accounted |= legacy.expected_keys(storage, row)

    if dry_run:
        for row in rows:
            status = _planned(storage, legacy, row, source, with_columns)
            counts[status] += 1
            if verbose:
                click.echo(f"  {status:<11} hubfile {row.id}  {_where(storage, row)}")
    else:
        from splent_io.splent_feature_hubfile.models import Hubfile

        owners = {row.id: row.user_id for row in rows}
        datasets = sorted({row.dataset_id for row in rows})
        for current in datasets:
            hubfiles = (
                Hubfile.query.filter_by(dataset_id=current).order_by(Hubfile.id).all()
            )
            for hubfile in hubfiles:
                if hubfile.storage_key:
                    counts["done"] += 1
                    continue
                status = legacy.settle(
                    hubfile, owners[hubfile.id], storage, source=source, link=link
                )
                counts[status] += 1
                if verbose:
                    click.echo(
                        f"  {status:<11} hubfile {hubfile.id}  {_where(storage, hubfile, owners[hubfile.id])}"
                    )
            db.session.commit()
            if source is None and hubfiles:
                legacy.prune(storage, owners[hubfiles[0].id], current)

    orphans = sorted(legacy.legacy_files(storage, source) - accounted)
    if dataset_id is not None:
        prefix = "/dataset_{}/".format(dataset_id)
        orphans = [key for key in orphans if prefix in f"/{key}"]
    _report(counts, orphans, len(rows), dry_run, verbose)


def _planned(storage, legacy, row, source, with_columns) -> str:
    """What the move would do with ``row``, without doing it."""
    if with_columns and row.storage_key:
        return "done"
    key = storage.source_key(row.dataset_id, row.id)
    origin = legacy._source_backend(storage, source)
    old_key = storage.legacy_source_key(row, owner_id=row.user_id)
    if storage.backend.exists(key) and not origin.exists(old_key):
        with storage.backend.local_file(key) as path:
            status, _, _ = legacy.verify(path, row.size, row.checksum)
        return legacy.CONFLICT if status == legacy.MISMATCH else status
    if not origin.exists(old_key):
        return legacy.MISSING
    with origin.local_file(old_key) as path:
        status, _, _ = legacy.verify(path, row.size, row.checksum)
    return status


def _where(storage, row, owner_id=None) -> str:
    owner = owner_id if owner_id is not None else row.user_id
    old = storage.legacy_source_key(row, owner_id=owner)
    return f"{old} -> {storage.source_key(row.dataset_id, row.id)}"


def _report(counts, orphans, total, dry_run, verbose):
    verb = "would move" if dry_run else "moved"
    moved = counts["ok"] + counts["mismatch"] + counts["unverified"]
    click.echo(
        f"{total} files: {verb} {moved} "
        f"({counts['ok']} ok, {counts['mismatch']} mismatch, "
        f"{counts['unverified']} unverified), {counts['done']} already under "
        f"their key, {counts['missing']} missing."
    )
    if counts["conflict"]:
        click.echo(
            f"{counts['conflict']} files have another file at their key, which "
            "is not theirs: they keep none, for an operator to look at."
        )
    if orphans:
        click.echo(
            f"{len(orphans)} files of the old layout belong to no file of a "
            "dataset, and stay where they are:"
        )
        for key in orphans if verbose else orphans[:20]:
            click.echo(f"  {key}")
        if not verbose and len(orphans) > 20:
            click.echo(f"  ... and {len(orphans) - 20} more (-v lists them all).")


def _reverse(storage, dataset_id, dry_run, verbose):
    from splent_io.splent_feature_hubfile import legacy
    from splent_io.splent_feature_hubfile.models import Hubfile

    query = Hubfile.query.filter(Hubfile.storage_key.isnot(None))
    if dataset_id is not None:
        query = query.filter(Hubfile.dataset_id == dataset_id)
    back = kept = 0
    for hubfile in query.order_by(Hubfile.dataset_id, Hubfile.id).all():
        owner_id = hubfile.dataset.user_id
        if dry_run:
            free = not storage.backend.exists(
                storage.legacy_source_key(hubfile, owner_id=owner_id)
            )
        else:
            free = legacy.unsettle(hubfile, owner_id, storage)
        back += free
        kept += not free
        if verbose or not free:
            click.echo(
                f"  {'back' if free else 'kept':<5} hubfile {hubfile.id}  "
                f"{storage.legacy_source_key(hubfile, owner_id=owner_id)}"
            )
    if not dry_run:
        db.session.commit()
    verb = "would go" if dry_run else "went"
    click.echo(
        f"{back} files {verb} back to the old layout; {kept} stay under their "
        "key, their place there taken by another file."
    )


@click.command("uploads-cleanup")
@click.option("--dry-run", is_flag=True, help="Count what would go, remove nothing.")
def uploads_cleanup(dry_run):
    """Remove the expired uploads under way and the old temporaries."""
    from splent_io.splent_feature_hubfile.uploads import UploadSessionService

    report = UploadSessionService().sweep(dry_run=dry_run)
    hours = current_app.config.get("HUBFILE_UPLOAD_EXPIRY_HOURS")
    verb = "would go" if dry_run else "went"
    click.echo(
        f"{report['uploads']} uploads with no file for {hours} h, holding "
        f"{report['staged_files']} files, {report['orphan_folders']} folders of "
        f"uploads without a row and {report['temporaries']} temporaries {verb}."
    )


cli_commands = [storage_migrate, uploads_cleanup]
