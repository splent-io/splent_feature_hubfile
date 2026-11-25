"""The kinds of file a hub takes, and what is checked as each one comes in
(HF-5).

A file type is registered by the feature that knows it: uvl registers
"uvl", and this feature "file", any file, so a hub without the UVL layer
takes files all the same. Each one says, by the configuration keys
it names, which extensions it takes (whatever their case) and how big a file
of it may be, and the features that know more about it add to it:

- ``register_ingest_validator(type, fn)``: ``fn(path, name)`` answers a list
  of what is wrong with the file (empty when nothing is). uvl checks a UVL
  model's syntax. A file one of them refuses is not taken, wherever it
  comes from: the upload zone, a ZIP, GitHub, an import, the API, a
  replaced file or a new version (validate_on_ingest).
- ``register_ingest_handler(type, fn)``: ``fn(hubfile)`` runs when a file of
  the type joins a dataset, in the same transaction. uvl gives a UVL model
  its feature model there.
- ``register_removal_handler(type, fn)``: ``fn(hubfile)`` runs when a file of
  the type leaves a dataset that stays (a draft's file removed,
  HubfileService.remove), in the same transaction, before its row goes:
  what the ingest handler made of it goes with it (uvl's feature model).
- ``register_derived_format(name, extension, type)``: what a feature derives
  from each file of the type, stored by the storage under the file's key
  (uvl's Glencoe, DIMACS and SPLOT exports), which a dataset's archive
  carries next to its files.

A type whose extensions are empty takes nothing. The "file" type is off by
default (HUBFILE_FILE_EXTENSIONS is empty); ["*"] takes any file. A ZIP is
not a type but a container (HUBFILE_ZIP_MAX_SIZE): the files in it are taken
one by one. A hub with HUBFILE_UNPACK_ARCHIVES false unpacks none, and a ZIP
is then a file like any other, which a type takes or not.

The registry is the process's, as the template hooks are: a type registered
twice is the same type, and a validator or a handler is kept once.
"""

import logging
from dataclasses import dataclass

from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

#: The type of any file, this feature's own.
GENERIC = "file"
ARCHIVE_EXTENSIONS = (".zip",)
#: What a request with a file carries besides it: the multipart envelope and
#: the other fields of the form.
REQUEST_MARGIN = 1024 * 1024


@dataclass
class ArtifactType:
    name: str
    label: str
    #: The configuration key of the extensions it takes, and of the most
    #: bytes a file of it may have.
    extensions_key: str
    max_size_key: str
    #: Its folder in a dataset's archive (uvl, for a UVL model).
    folder: str
    #: What the pages call its files, in the plural: "UVL files".
    noun: str = ""

    def extensions(self, config=None) -> list[str]:
        """The extensions it takes, lower case and with their dot, or ["*"]."""
        return normalize_extensions(_config(config).get(self.extensions_key))

    def max_bytes(self, config=None) -> int | None:
        """The most bytes a file of it may have, None for no limit."""
        return size_in_bytes(_config(config).get(self.max_size_key))

    def takes(self, name: str, config=None) -> bool:
        extensions = self.extensions(config)
        if "*" in extensions:
            return True
        lowered = (name or "").lower()
        return any(lowered.endswith(extension) for extension in extensions)


@dataclass(frozen=True)
class DerivedFormat:
    name: str
    extension: str
    source_type: str


_types: dict[str, ArtifactType] = {}
_validators: dict[str, list] = {}
_handlers: dict[str, list] = {}
_removal_handlers: dict[str, list] = {}
_derived: dict[str, DerivedFormat] = {}


def _config(config=None):
    if config is not None:
        return config
    return current_app.config if has_app_context() else {}


def _keep_once(registry: dict, type_name: str, fn) -> None:
    """Add ``fn`` to the list of ``type_name``, once: an app built again
    registers its features again."""
    listed = registry.setdefault(type_name, [])
    identity = (getattr(fn, "__module__", None), getattr(fn, "__qualname__", fn))
    for index, known in enumerate(listed):
        if (
            getattr(known, "__module__", None),
            getattr(known, "__qualname__", known),
        ) == identity:
            listed[index] = fn
            return
    listed.append(fn)


def register_artifact_type(
    name: str,
    label: str,
    *,
    extensions: str,
    max_size: str,
    folder: str | None = None,
    noun: str | None = None,
) -> ArtifactType:
    """Register the file type ``name``: ``extensions`` and ``max_size`` are
    the configuration keys it is read from, ``folder`` its folder in an
    archive (``name`` by default), ``noun`` what the pages call its files
    (the label in the plural by default)."""
    kind = ArtifactType(
        name=name,
        label=label,
        extensions_key=extensions,
        max_size_key=max_size,
        folder=folder or name,
        noun=noun or f"{label}s",
    )
    _types[name] = kind
    return kind


def register_ingest_validator(type_name: str, validator) -> None:
    """``validator(path, name)`` checks each file of ``type_name`` that
    comes in, and answers what is wrong with it."""
    _keep_once(_validators, type_name, validator)


def register_ingest_handler(type_name: str, handler) -> None:
    """``handler(hubfile)`` runs as a file of ``type_name`` joins a dataset."""
    _keep_once(_handlers, type_name, handler)


def register_removal_handler(type_name: str, handler) -> None:
    """``handler(hubfile)`` runs as a file of ``type_name`` leaves a dataset
    that stays."""
    _keep_once(_removal_handlers, type_name, handler)


def register_derived_format(name: str, extension: str, source_type: str) -> None:
    _derived[name] = DerivedFormat(name, extension, source_type)


def get_type(name: str) -> ArtifactType | None:
    return _types.get(name)


def artifact_types(config=None) -> list[ArtifactType]:
    """The types that take something, in the order they were registered,
    the generic one last."""
    taking = [kind for kind in _types.values() if kind.extensions(config)]
    return sorted(taking, key=lambda kind: kind.name == GENERIC)


def type_for(name: str, config=None) -> ArtifactType | None:
    """The type a file called ``name`` is, None when the hub takes none."""
    return next(
        (kind for kind in artifact_types(config) if kind.takes(name, config)), None
    )


def type_of(hubfile) -> str:
    """The type of a stored file: its row's, or its name's when the row
    predates the column."""
    if getattr(hubfile, "artifact_type", None):
        return hubfile.artifact_type
    kind = type_for(hubfile.name)
    return kind.name if kind else GENERIC


def files_noun(config=None) -> str:
    """What the pages call the files of the hub: the noun of the one type
    that takes them ("UVL files" on a hub of UVL models), or "files" when several do, or
    none."""
    kinds = artifact_types(config)
    return kinds[0].noun if len(kinds) == 1 else "files"


def accept(hubfile=None, config=None) -> str:
    """The extensions a file input takes, for its accept attribute: those
    of the type of ``hubfile``, or of every type the hub takes, or "" for
    any file."""
    if hubfile is not None:
        kind = get_type(type_of(hubfile))
        kinds = [kind] if kind is not None else []
    else:
        kinds = artifact_types(config)
    extensions = [ext for kind in kinds for ext in kind.extensions(config)]
    if not extensions or "*" in extensions:
        return ""
    return ",".join(dict.fromkeys(extensions))


def archive_folder(type_name: str) -> str:
    kind = _types.get(type_name)
    return kind.folder if kind else type_name


def derived_format(name: str, type_name: str | None = None) -> DerivedFormat | None:
    derived = _derived.get(name)
    if derived is None or (type_name and derived.source_type != type_name):
        return None
    return derived


def derived_formats(type_name: str | None = None) -> list[DerivedFormat]:
    return [d for d in _derived.values() if type_name in (None, d.source_type)]


def original_folders(config=None) -> list[str]:
    """The folders of an archive that hold files as they were uploaded (uvl,
    files), none of what is derived from them."""
    return list(dict.fromkeys(kind.folder for kind in artifact_types(config)))


def archive_formats(config=None) -> list[str]:
    """The folders of an archive of a dataset: those of the types the hub
    takes, the generic one last, then what is derived from them, in the
    order they were registered (uvl, glencoe, dimacs, splot on a hub of UVL
    models)."""
    kinds = artifact_types(config)
    taken = {kind.name for kind in kinds}
    folders = list(dict.fromkeys(kind.folder for kind in kinds))
    return folders + [
        d.name
        for d in _derived.values()
        if d.source_type in taken and d.name not in folders
    ]


def unpacks_archives(config=None) -> bool:
    """Whether a ZIP that comes in is unpacked into the files it holds
    (HUBFILE_UNPACK_ARCHIVES, true by default)."""
    return bool(_config(config).get("HUBFILE_UNPACK_ARCHIVES", True))


def is_archive(name: str, config=None) -> bool:
    """Whether ``name`` is a ZIP the hub unpacks. None is when the hub
    unpacks no ZIP: a ZIP is then a file of the type that takes it."""
    if not unpacks_archives(config):
        return False
    lowered = (name or "").lower()
    return any(lowered.endswith(extension) for extension in ARCHIVE_EXTENSIONS)


def validate_on_ingest(
    path: str, name: str, kind: ArtifactType, size: int
) -> list[str]:
    """What is wrong with the file ``name`` at ``path``, as a file of
    ``kind`` of ``size`` bytes: too big, or refused by one of the type's
    validators. Empty when the hub takes it."""
    limit = kind.max_bytes()
    if limit is not None and size > limit:
        return [
            f"{name} is {size_text(size)}, more than the {size_text(limit)} "
            f"a {kind.label} may have."
        ]
    problems = []
    for validator in _validators.get(kind.name, ()):
        try:
            problems.extend(validator(path, name) or ())
        except Exception:  # noqa: BLE001 - a broken check refuses, it does not crash
            logger.exception("The %s check of %s failed", kind.name, name)
            problems.append(f"{name} could not be checked.")
    return problems


def run_ingest_handlers(hubfile) -> None:
    for handler in _handlers.get(type_of(hubfile), ()):
        handler(hubfile)


def run_removal_handlers(hubfile) -> None:
    for handler in _removal_handlers.get(type_of(hubfile), ()):
        handler(hubfile)


# ── Limits, for the upload zone and the request ─────────────────────────────


def upload_limits(config=None) -> dict:
    """What the upload zone takes and how big each may be: the types, the
    ZIP and the largest request, from which the zone's Dropzone settings,
    its help text and the request cap of the upload all come."""
    config = _config(config)
    types = [
        {
            "name": kind.name,
            "label": kind.label,
            "extensions": kind.extensions(config),
            "max_bytes": kind.max_bytes(config),
        }
        for kind in artifact_types(config)
    ]
    # A hub that unpacks no ZIP has none to take as a container.
    unpacks = unpacks_archives(config)
    archive = {
        "extensions": list(ARCHIVE_EXTENSIONS) if unpacks else [],
        "max_bytes": size_in_bytes(config.get("HUBFILE_ZIP_MAX_SIZE")),
    }
    limits = [entry["max_bytes"] for entry in types]
    if unpacks:
        limits.append(archive["max_bytes"])
    return {
        "types": types,
        "archive": archive,
        # None when a limit is missing, or there is none: the request keeps
        # the app's cap.
        "request_max_bytes": (
            None if not limits or None in limits else max(limits) + REQUEST_MARGIN
        ),
    }


def normalize_extensions(value) -> list[str]:
    """[".uvl"] from ".uvl", "uvl", "UVL, .Uvl" or a list of them."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    extensions = []
    for item in items:
        text = str(item).strip().lower()
        if not text:
            continue
        if text != "*" and not text.startswith("."):
            text = f".{text}"
        if text not in extensions:
            extensions.append(text)
    return extensions


_SIZE_UNITS = {"": 1, "B": 1, "K": 1024, "KB": 1024, "M": 1024**2, "MB": 1024**2}
_SIZE_UNITS.update({"G": 1024**3, "GB": 1024**3})


def size_in_bytes(value) -> int | None:
    """Bytes from 10M, 1G, 524288 or an int; None for 0, none or nothing,
    as the framework reads a size."""
    if value is None or value is False:
        return None
    if isinstance(value, int):
        return value or None
    raw = str(value).strip().upper().replace(" ", "")
    if raw in ("", "0", "NONE", "UNLIMITED"):
        return None
    digits = raw.rstrip("KMGB")
    try:
        return int(digits) * _SIZE_UNITS[raw[len(digits) :]] or None
    except (KeyError, ValueError):
        raise ValueError(f"{value!r} is not a size such as 10M, 1G or 524288")


def size_text(size: int) -> str:
    """10 MB, 512 KB or 100 bytes, rounded to one decimal: the framework's
    format_size, the way every page says a size."""
    from splent_framework.sizes import format_size

    return format_size(size)
