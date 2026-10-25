"""The file types a hub takes (HF-5): which ones, by extension whatever its
case, how big a file of each may be, and what their checks say of it.

A type is registered by the feature that knows it, and reads its
extensions and its limit from the configuration keys it names. The upload
zone, its help text and the request cap of the upload all come from the
same limits (upload_limits).
"""

import pytest

from splent_io.splent_feature_hubfile import artifacts
from splent_io.splent_feature_hubfile.artifacts import (
    normalize_extensions,
    size_in_bytes,
    size_text,
)

CONFIG = {
    "UVL_EXTENSIONS": [".uvl"],
    "UVL_MAX_SIZE": 10 * 1024 * 1024,
    "HUBFILE_FILE_EXTENSIONS": [],
    "HUBFILE_FILE_MAX_SIZE": 20 * 1024 * 1024,
    "HUBFILE_ZIP_MAX_SIZE": 100 * 1024 * 1024,
}


@pytest.fixture
def registry(isolated_artifacts):
    """Two types and nothing else: the checks, handlers and derived formats
    the features of the product registered are left out."""
    for table in (
        "_types",
        "_validators",
        "_handlers",
        "_removal_handlers",
        "_derived",
    ):
        getattr(isolated_artifacts, table).clear()
    isolated_artifacts.register_artifact_type(
        "uvl", "UVL model", extensions="UVL_EXTENSIONS", max_size="UVL_MAX_SIZE"
    )
    isolated_artifacts.register_artifact_type(
        artifacts.GENERIC,
        "file",
        extensions="HUBFILE_FILE_EXTENSIONS",
        max_size="HUBFILE_FILE_MAX_SIZE",
        folder="files",
    )
    return isolated_artifacts


@pytest.mark.parametrize("name", ["model.uvl", "Model.UVL", "a.b.Uvl"])
def test_a_type_takes_its_extensions_whatever_their_case(registry, name):
    assert registry.type_for(name, CONFIG).name == "uvl"


def test_a_hub_takes_nothing_else_unless_the_generic_type_is_on(registry):
    assert registry.type_for("paper.pdf", CONFIG) is None

    any_file = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": ["*"]}
    some = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": [".csv"]}

    assert registry.type_for("paper.pdf", any_file).name == "file"
    # The specific type first, the generic one last.
    assert registry.type_for("model.uvl", any_file).name == "uvl"
    assert registry.type_for("data.CSV", some).name == "file"
    assert registry.type_for("paper.pdf", some) is None


def test_a_type_with_no_extensions_takes_nothing(registry):
    config = {**CONFIG, "UVL_EXTENSIONS": []}

    assert [kind.name for kind in registry.artifact_types(config)] == []
    assert registry.type_for("model.uvl", config) is None


@pytest.mark.parametrize(
    "value, extensions",
    [
        (".uvl", [".uvl"]),
        ("UVL, .Uvl,  json", [".uvl", ".json"]),
        ([".uvl", "XML"], [".uvl", ".xml"]),
        ("*", ["*"]),
        ("", []),
        (None, []),
    ],
)
def test_extensions_are_read_lower_case_with_their_dot(value, extensions):
    assert normalize_extensions(value) == extensions


@pytest.mark.parametrize(
    "value, size",
    [
        ("10M", 10 * 1024 * 1024),
        ("1G", 1024**3),
        ("512 KB", 512 * 1024),
        ("524288", 524288),
        (4096, 4096),
        ("0", None),
        ("none", None),
        (None, None),
    ],
)
def test_sizes_are_read_as_the_framework_reads_them(value, size):
    assert size_in_bytes(value) == size


def test_a_size_that_is_not_one_is_refused():
    with pytest.raises(ValueError):
        size_in_bytes("20Q")


@pytest.mark.parametrize(
    "size, text",
    [
        (10 * 1024 * 1024, "10 MB"),
        (1536, "1.5 KB"),
        (100, "100 bytes"),
        (1024**3, "1 GB"),
    ],
)
def test_sizes_are_written_as_a_person_reads_them(size, text):
    assert size_text(size) == text


def test_a_file_bigger_than_its_type_takes_is_refused(registry, test_app, tmp_path):
    path = tmp_path / "big.uvl"
    path.write_text("x")
    kind = registry.get_type("uvl")

    with test_app.app_context():
        test_app.config["UVL_MAX_SIZE"] = 1024
        try:
            problems = registry.validate_on_ingest(str(path), "big.uvl", kind, 2048)
        finally:
            test_app.config["UVL_MAX_SIZE"] = CONFIG["UVL_MAX_SIZE"]

    assert problems == ["big.uvl is 2 KB, more than the 1 KB a UVL model may have."]


def test_the_checks_of_a_type_say_what_is_wrong(registry, test_app, tmp_path):
    path = tmp_path / "m.uvl"
    path.write_text("features")
    seen = []

    def syntax(file_path, name):
        seen.append((file_path, name))
        return ["Line 1:0 - no root feature"]

    def broken(file_path, name):
        raise RuntimeError("the checker crashed")

    registry.register_ingest_validator("uvl", syntax)
    registry.register_ingest_validator("uvl", broken)
    # Registered again, as a second app does: kept once.
    registry.register_ingest_validator("uvl", syntax)

    with test_app.app_context():
        problems = registry.validate_on_ingest(
            str(path), "m.uvl", registry.get_type("uvl"), 8
        )

    assert seen == [(str(path), "m.uvl")]
    assert problems == ["Line 1:0 - no root feature", "m.uvl could not be checked."]


def test_the_handlers_of_a_type_run_for_its_files(registry):
    ran = []
    registry.register_ingest_handler("uvl", lambda hubfile: ran.append(hubfile.name))

    class File:
        artifact_type = "uvl"
        name = "m.uvl"

    registry.run_ingest_handlers(File())
    File.artifact_type = "file"
    registry.run_ingest_handlers(File())

    assert ran == ["m.uvl"]


def test_the_removal_handlers_of_a_type_run_for_its_files(registry):
    ran = []
    registry.register_removal_handler("uvl", lambda hubfile: ran.append(hubfile.name))
    # Registered again when the app is built again: kept once.
    registry.register_removal_handler("uvl", lambda hubfile: ran.append(hubfile.name))

    class File:
        artifact_type = "uvl"
        name = "m.uvl"

    registry.run_removal_handlers(File())
    File.artifact_type = "file"
    registry.run_removal_handlers(File())

    assert ran == ["m.uvl"]


def test_derived_formats_follow_the_folders_of_the_types(registry):
    registry.register_derived_format("glencoe", ".json", "uvl")
    registry.register_derived_format("dimacs", ".cnf", "uvl")

    assert registry.archive_formats(CONFIG) == ["uvl", "glencoe", "dimacs"]
    with_files = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": ["*"]}
    assert registry.archive_formats(with_files) == ["uvl", "files", "glencoe", "dimacs"]
    assert registry.derived_format("glencoe", "uvl").extension == ".json"
    assert registry.derived_format("glencoe", "file") is None
    assert [d.name for d in registry.derived_formats("uvl")] == ["glencoe", "dimacs"]


def test_the_limits_of_the_upload_come_from_the_types(registry):
    limits = registry.upload_limits(CONFIG)

    assert limits["types"] == [
        {
            "name": "uvl",
            "label": "UVL model",
            "extensions": [".uvl"],
            "max_bytes": 10 * 1024 * 1024,
        }
    ]
    assert limits["archive"] == {"extensions": [".zip"], "max_bytes": 100 * 1024 * 1024}
    # The largest of them, and the room the form takes around it.
    assert limits["request_max_bytes"] == 100 * 1024 * 1024 + artifacts.REQUEST_MARGIN


def test_a_hub_that_unpacks_no_zip_takes_one_as_a_file(registry):
    """HUBFILE_UNPACK_ARCHIVES false: a ZIP is no container, so the zone
    takes none as one, and a type that takes any file takes it."""
    kept = {
        **CONFIG,
        "HUBFILE_UNPACK_ARCHIVES": False,
        "HUBFILE_FILE_EXTENSIONS": ["*"],
        "HUBFILE_FILE_MAX_SIZE": 20 * 1024 * 1024,
    }

    limits = registry.upload_limits(kept)

    assert registry.is_archive("data.zip", CONFIG)
    assert not registry.is_archive("data.zip", kept)
    assert registry.type_for("data.zip", kept).name == "file"
    assert limits["archive"]["extensions"] == []
    # The ZIP's limit is no file's any more: the largest is the types'.
    assert limits["request_max_bytes"] == 20 * 1024 * 1024 + artifacts.REQUEST_MARGIN


def test_a_limit_left_out_keeps_the_apps_cap(registry):
    limits = registry.upload_limits({**CONFIG, "HUBFILE_ZIP_MAX_SIZE": None})

    assert limits["request_max_bytes"] is None


def test_what_the_pages_call_the_files(registry):
    """One type that takes files names them ("UVL models" by its label, or
    the noun it registers); several, or none, are files."""
    any_file = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": ["*"]}
    nothing = {**CONFIG, "UVL_EXTENSIONS": []}

    assert registry.files_noun(CONFIG) == "UVL models"
    assert registry.files_noun(any_file) == "files"
    assert registry.files_noun(nothing) == "files"
    registry.register_artifact_type(
        "uvl",
        "UVL model",
        extensions="UVL_EXTENSIONS",
        max_size="UVL_MAX_SIZE",
        noun="UVL files",
    )
    assert registry.files_noun(CONFIG) == "UVL files"


def test_what_a_file_input_takes(registry):
    some = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": [".csv", ".UVL"]}
    any_file = {**CONFIG, "HUBFILE_FILE_EXTENSIONS": ["*"]}

    class Row:
        artifact_type = "uvl"
        name = "m.uvl"

    assert registry.accept(config=CONFIG) == ".uvl"
    assert registry.accept(config=some) == ".uvl,.csv"
    assert registry.accept(config=any_file) == ""
    assert registry.accept(Row(), config=some) == ".uvl"
