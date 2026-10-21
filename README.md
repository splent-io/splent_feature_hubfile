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

## What it adds to the dataset pages

dataset names none of the features above it. It opens slots, and this
feature fills them from `hooks.py`.

| Slot | What goes in |
|------|--------------|
| `dataset.form.scripts` | The bundle of the upload dropzone, ahead of dataset's own on the upload and edit form |
| `dataset.view.meta` | The file tree of the dataset page |
| `dataset.view.workbench` | The model picker, the UVL panel and its exports |
| `dataset.view.scripts` | CodeMirror and the workbench's script |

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
