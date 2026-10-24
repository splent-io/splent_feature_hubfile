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

A file lives in its dataset's folder, under the product's protected uploads
directory.

```text
<PROTECTED_UPLOADS_DIR>/hubfile/user_<owner>/dataset_<id>/<format>/<path>
```

The dataset feature owns that layout (`splent_feature_dataset.storage`),
since deleting, zipping and moving a dataset all work on the folder.
`splent_feature_hubfile.storage` hands the same `storage_root` and
`dataset_dir` on, so this feature and the ones above it (featuremodel, the
format writers) keep asking it. That is why the contract requires
`dataset>=0.1.1`, the first release with the layout.

## Configuration

Every setting has a working default, declared in `[tool.splent.config]`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `HUBFILE_TASKS_MODE` | `""` | How the processing of the domain features runs: `thread` (empty), `rq` or `sync` |
| `HUBFILE_MAX_UNZIPPED_BYTES` | `536870912` | Most bytes the ZIPs of one upload may unpack to (512 MiB), checked before they unpack and counted as they do |
| `HUBFILE_MAX_FILES` | `20000` | Most files the ZIPs of one upload may hold |
| `HUBFILE_MAX_ZIP_RATIO` | `200` | Most a file of more than 1 MiB may grow from its compressed size; more is refused as a ZIP bomb |

A ZIP over any of them is refused with `ZipLimitError` (a `ValueError`) and
leaves nothing unpacked.

## Who reads a file

A file is read by whoever may read its dataset: hubfile asks dataset's
access policy (`DatasetAccessPolicy`, through the service locator) on every
route that serves a file, its page, its LaTeX or its workbench content, and
anyone else gets a 404, as for a file that does not exist. The routes that
take a DOI go through the policy's lookup by DOI: a 404 for metadata a
deletion left without its dataset, and 410 (451 for a legal reason) for a
withdrawn dataset. Which uploaded files are UVL models is dataset's
`is_uvl`'s answer, whatever the case of their extension.

## An account that goes

hubfile listens to auth's `user-deleting`: the account's visits to files and
downloads of them stay counted without it, in the same transaction as its
deletion. The files of its drafts go with the drafts, which dataset deletes,
and so do their records.

## What it adds to the dataset pages

dataset names none of the features above it. It opens slots, and this
feature fills them from `hooks.py`.

| Slot | What goes in |
|------|--------------|
| `dataset.form.upload` | The upload zone of the upload form: a Dropzone that stages each file as it is dropped, and the import from a GitHub repository, with the files dataset's import from a URL staged |
| `dataset.form.scripts` | The bundle of the upload zone, ahead of dataset's own on the upload and edit form |
| `dataset.view.meta` | The file tree of the dataset page |
| `dataset.view.workbench` | The model picker, the UVL panel and its exports |
| `dataset.view.scripts` | CodeMirror and the workbench's script |

The upload zone is the provider of dataset's upload contract
(`window.SPLENT.dataset.uploads`, which dataset's README describes):
`assets/js/upload_zone.js` registers it once the zone is ready, answers
`files()` with Dropzone's files and their states as the contract's text
(`queued`, `uploading`, `success`, `error`, `canceled`) and `hasErrors()`,
and says `changed()` whenever a file is added, sent, fails or is removed.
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
