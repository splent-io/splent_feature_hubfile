# splent_feature_hubfile

The `hubfile` feature of a [SPLENT](https://splent.io) product line.

A SPLENT feature is a Python package that a product composes with others:
its models, routes, services, templates and hooks are registered when the
product starts. What this feature provides and requires is listed in the
`[tool.splent.contract]` section of `pyproject.toml`, which
`splent feature:contract --write` keeps in sync with the source.

## Use it in a product

```bash
splent feature:add splent_feature_hubfile
```

## Where the files live

One storage keeps them, by key (`storage.py`, `StorageService`), never
under a path built by hand:

```text
datasets/<dataset_id>/src/<hubfile_id>               a file of a dataset
datasets/<dataset_id>/derived/<hubfile_id>/<format>  what is derived from it (flamapy)
uploads/<upload_id>/<staged_id>                      a file staged for an upload
tmp/<stamp>-<token>/                                 temporaries, swept once they expire
trash/<stamp>_dataset_<dataset_id>/                  what a deletion took (DL-2)
```

A key names neither the owner nor the file, so a transfer is an UPDATE of
the dataset's owner, and a name with spaces, accents or a `..` in it is
only a column. A file whose content is replaced gets a key of its own,
`datasets/<id>/src/<file>-<revision>`, and the old one goes once the
replacement commits. The row says where its file is (`storage_key`), what
was found when it moved (`storage_status`), what its checksum is
(`checksum_algo`: sha256, or md5 for the rows of uvlhub before 2.0), the
sha256 of its content whatever the checksum is (`content_sha256`), and its
type (`artifact_type`, see below).

The keys live in a backend: `LocalStorageBackend`, a folder,
`HUBFILE_STORAGE_ROOT`, by default the `hubfile` folder of the product's
protected uploads (`PROTECTED_UPLOADS_DIR`), which production mounts as a
volume. `StorageBackend` is the interface another one (S3) implements:
`local_file` downloads to a temporary file, `writing` uploads once the block
ends, `send` redirects or streams. Nothing is written over: a file is
written next to its key and renamed onto it, and a file of the store itself
(a staged upload, what a ZIP unpacked to, a mirror of the old layout) is
linked to its key rather than copied, so a hard link never changes the copy
it came from. A reader that needs a path (flamapy, factlabel) gets one with
the file's extension, a link to the content.

Inside a transaction a file is placed at its key at once, and the
transaction decides what stays: once it commits, the copy it came from (the
staged upload) goes; if it rolls back, the file placed goes. So a committed
row always has its bytes, and a refused upload leaves none. A deleted file,
or every file of a deleted dataset, goes to the trash once the deletion
commits, and a rollback keeps them where they were. The hubfile-created
signal comes once the content is at its key.

### Moving the layout of hubfile 0.4

hubfile 0.4 and earlier kept the files in their owner's folder. A row
without a key is still there, and is read from there until
`storage-migrate` moves it.

| Layout of hubfile 0.4 (under the same root) | Key |
|---|---|
| `user_<owner>/dataset_<id>/uvl/<directory_path>/<name>` | `datasets/<id>/src/<hubfile_id>` |
| `user_<owner>/dataset_<id>/<format>/<directory_path>/<stem>.<extension>`, for glencoe (.json), dimacs (.cnf) and splot (.splx) | `datasets/<id>/derived/<hubfile_id>/<format>` |
| `uploads/temp/<user_id>/` (outside the store, the old staging) | not moved: nothing reads it any more |
| `trash/` | stays |

```bash
splent feature:hubfile storage-migrate --dry-run -v   # what would move, touching nothing
splent feature:hubfile storage-migrate                # move, dataset by dataset
splent feature:hubfile storage-migrate --dataset 42
splent feature:hubfile storage-migrate --source <root>/.legacy_mirror --link
splent feature:hubfile storage-migrate --reverse      # back, before returning to hubfile 0.4
```

Each file is checked against its row before it moves, its size and its
checksum with its algorithm, and the sha256 of its content is written down
(DM-16). It moves all the same when they differ, as `mismatch`; a checksum
of no known algorithm (the seeds') moves as `unverified`; a row whose file
is not there keeps no key, as `missing`, and is looked for again on the
next run; one with another file at its key, which does not match it,
keeps none either, as `conflict`. The command commits each dataset, so it can stop and run again: a
row with a key is done, and a file already at its key from a run cut short
is taken as it is. The files of the old layout no row names are listed and
stay. A dry run works on a database that does not have this release's
columns yet; a real run needs its migrations. A transfer of a dataset moves
its files the same way first, in its own transaction.

For the migration of uvlhub.io (MIG-05): mirror `uploads/` into
`<root>/.legacy_mirror/`, inside the same mount as the store, and run the
command with `--source` and `--link`: each file is hard linked to its key,
the mirror stays as it is, and `hubfiles.storage_status` says what was
found. A file `missing` or in `mismatch` is the one to recover from Zenodo.
The migrator may write `storage_key` itself instead: any key under
`datasets/<id>/` is read as the row says.

## Configuration

Every setting has a working default, declared in `[tool.splent.config]`
with its type in `[tool.splent.config_schema]`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `HUBFILE_TASKS_MODE` | `""` | How the processing of the domain features runs: `thread` (empty), `rq` or `sync` |
| `HUBFILE_STORAGE_ROOT` | `""` | Where the files are kept. Empty is the `hubfile` folder of `PROTECTED_UPLOADS_DIR`, where hubfile 0.4 kept them. A folder elsewhere has to be a volume too |
| `HUBFILE_STORAGE_BACKEND` | `"local"` | The store that holds them |
| `HUBFILE_UPLOAD_EXPIRY_HOURS` | `24` | How long an upload under way lasts after its last file, and how old a temporary may get |
| `HUBFILE_FILE_EXTENSIONS` | `[]` | The extensions of the generic file type, `["*"]` for any file. Empty takes none |
| `HUBFILE_FILE_MAX_SIZE` | `"20M"` | The largest file of the generic type |
| `HUBFILE_ZIP_MAX_SIZE` | `"100M"` | The largest ZIP an upload takes, before it unpacks |
| `HUBFILE_MAX_UNZIPPED_BYTES` | `536870912` | Most bytes the ZIPs of one upload may unpack to (512 MiB), checked before they unpack and counted as they do |
| `HUBFILE_MAX_FILES` | `20000` | Most files the ZIPs of one upload may hold |
| `HUBFILE_MAX_ZIP_RATIO` | `200` | Most a file of more than 1 MiB may grow from its compressed size; more is refused as a ZIP bomb |

A ZIP over any of the last three is refused, with the reason, and leaves
nothing unpacked.

## Who reads a file

A file is read by whoever may read its dataset: hubfile asks dataset's
access policy (`DatasetAccessPolicy`, through the service locator) on every
route that serves a file, its page, its LaTeX or its workbench content, and
anyone else gets a 404, as for a file that does not exist. The routes that
take a DOI go through the policy's lookup by DOI: a 404 for metadata a
deletion left without its dataset, and 410 (451 for a legal reason) for a
withdrawn dataset. Which files the hub takes is its registry of file types'
answer (below).

## Uploads

An upload under way has an id and a row (`upload_session`, `uploads.py`),
and each file staged in it another (`staged_file`), under the upload's key
(HF-4). The upload zone draws a new id, and nothing is made until its first
file comes. Each file the zone sends is checked as its type asks (below), a
ZIP unpacked within the limits of HF-2 and each file in it checked, and
what passes is staged; a file that does not pass is refused with the
reason, which the zone shows on it. The form sends the upload's id and the
parts it keeps (the files of a ZIP are one part), and dataset takes those
and nothing else, in the transaction that creates the dataset, and the
upload goes with it. The API and the import by URL stage their file in an
upload of their own, in the same transaction.

| Route | Does |
|---|---|
| `POST /hubfile/upload` | Stage a file (`file`, `upload_id`, `uuid`: the part) |
| `POST /hubfile/upload-github` | Stage a file of a GitHub repository (`upload_id`, `uuid`, `github_url`, `branch`, `file_path`) |
| `POST /hubfile/list-github-files` | The files of a folder of a repository the hub takes |
| `POST /hubfile/delete` | Take a part out (`upload_id`, `part`) |
| `POST /hubfile/clear_temp` | Empty the upload (`upload_id`) |

No GET deletes anything. Another account's upload is not there (404), and
an expired one is gone (410). An upload lasts `HUBFILE_UPLOAD_EXPIRY_HOURS`
after its last file came. `uploads-cleanup` removes the expired ones with
their files, the folders of uploads with no row, and the temporaries older
than that. Nothing runs it on a schedule, so run it from cron:

```text
0 * * * * docker exec <web container> bash -lc 'cd /workspace && splent feature:hubfile uploads-cleanup'
```

An account that goes takes its uploads with it.

## The file types a hub takes

`artifacts.py` keeps the registry (HF-5). A type is registered by the
feature that knows it, and names the configuration keys of its extensions
(whatever their case) and of its largest file:

- `uvl`, featuremodel's UVL model (`UVL_EXTENSIONS`, `UVL_MAX_SIZE`), with
  flamapy's syntax check and its derived formats;
- `file`, any file, this feature's own (`HUBFILE_FILE_EXTENSIONS`,
  `HUBFILE_FILE_MAX_SIZE`), which takes nothing until a product names its
  extensions, `["*"]` for any file: what a hub without the UVL layer uses.

`register_ingest_validator(type, fn)` adds a check, `fn(path, name)`
answering what is wrong with the file; `register_ingest_handler(type, fn)`
runs as a file of the type joins a dataset (featuremodel gives a UVL model
its feature model); `register_derived_format(name, extension, type)` names
what a feature derives from each file of the type, so an archive of a
dataset carries it. A file every check takes is stored; one refused by any
is not, wherever it comes from: the zone, a ZIP, GitHub, an import, the
API, a replaced file or a new version.

The upload zone, its help text and the request cap of the upload all come
from the same limits (`upload_limits`): Dropzone takes the extensions of
the types and `.zip`, refuses a file over its type's limit before sending
it, and says what each type takes. The upload route takes a request as big
as the largest file of any type or the largest ZIP, plus 1 MiB for the form
around it, and no other route does: the app's `MAX_CONTENT_LENGTH` stays
the cap of the rest, and one the deployment's environment sets is kept. A
body over the cap is a 413 the zone shows as the file's error. In uvlhub
that is 100 MiB and 1 MiB, so nginx's `client_max_body_size` needs to be
`101M` at least.

## An account that goes

hubfile listens to auth's `user-deleting`: the account's visits to files and
downloads of them stay counted without it, in the same transaction as its
deletion, and its uploads under way go. The files of its drafts go with the
drafts, which dataset deletes, and so do their records.

## What it adds to the dataset pages

dataset names none of the features above it. It opens slots, and this
feature fills them from `hooks.py`.

| Slot | What goes in |
|------|--------------|
| `dataset.form.upload` | The upload zone of the upload form: a Dropzone that stages each file in its upload as it is dropped, and the import from a GitHub repository, with the files dataset's import from a URL staged and the upload they are in |
| `dataset.form.scripts` | The bundle of the upload zone, ahead of dataset's own on the upload and edit form |
| `dataset.view.meta` | The file tree of the dataset page |
| `dataset.view.workbench` | The model picker, the UVL panel and its exports |
| `dataset.view.scripts` | CodeMirror and the workbench's script |

The upload zone is the provider of dataset's upload contract
(`window.SPLENT.dataset.uploads`, which dataset's README describes):
`assets/js/upload_zone.js` registers it once the zone is ready, answers
`files()` with Dropzone's files and their states as the contract's text
(`queued`, `uploading`, `success`, `error`, `canceled`) and `hasErrors()`,
says `changed()` whenever a file is added, sent, fails or is removed, and
answers `manifest()`, the upload and the parts the form sends.
dataset's steps ask only the contract, so this feature requires dataset
and dataset never names it. The zone needs the dataset release that opens
`dataset.form.upload` and defines the contract: with an earlier one the
upload step draws no zone.

## Third-party files

They ship in `assets/vendor`, each with its licence, which the wheel
carries too (`MANIFEST.in`).

| Files | Version | Licence | Used by |
|-------|---------|---------|---------|
| `npm/dropzone` | 5.9.3 | MIT | The upload zone, from the bundle |
| `npm/uvl-parser`, `npm/antlr4` | 0.5.0, 4.13.2 | LGPL-3.0, BSD-3-Clause | The syntax check of a dropped .uvl, from the bundle |
| `npm/codemirror` | 5.65.16 | MIT | The UVL panel of the workbench |
| `uvlhighlight` | 1.3 | LPPL-1.3c | The LaTeX export's ZIP, so its .tex compiles. A missing package is a 500, not a ZIP that does not compile |
| `uvl/uvl_logo.svg` | | See below | The header of the UVL panel |

The UVL logo is the one uvlhub drew from its own static folder. It comes
with no licence statement, and uvlhub's repository declares none, so it is
shipped as the Universal Variability Language's mark, to name the language
in the panel, and its terms are still to be confirmed with the UVL authors.

## Develop

```bash
splent feature:test splent_feature_hubfile
splent feature:contract splent_feature_hubfile
```

## Release

```bash
splent feature:release splent_feature_hubfile --dry-run --bump patch
splent feature:release splent_feature_hubfile
```

The first command rehearses the release and changes nothing. The second
publishes it to the git forge and to PyPI, and a PyPI version is permanent.
