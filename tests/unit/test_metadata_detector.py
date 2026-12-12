from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from bagintel.core.errors import InvalidInputError, UnsupportedFormatError
from bagintel.core.models import InputKind, StorageFormat
from bagintel.readers.detector import detect, sniff_file
from bagintel.readers.metadata import parse_metadata


def test_parse_v4_metadata(fx: Path) -> None:
    m = parse_metadata(fx / "split_sqlite" / "metadata.yaml")
    assert m.version == 4 and m.storage_identifier == "sqlite3"
    assert m.relative_file_paths == ("split_sqlite_0.db3", "split_sqlite_1.db3")
    assert m.message_count == 220 and m.duration_ns == 1_990_000_000
    assert {t.name: t.message_count for t in m.topics} == {"/odom": 20, "/imu": 200}
    assert m.ros_distro is None and m.compression_mode is None


def test_parse_v9_metadata_has_hashes_and_files(fx: Path) -> None:
    m = parse_metadata(fx / "jazzy_mcap" / "metadata.yaml")
    assert m.version == 9 and m.storage_identifier == "mcap"
    assert all(t.type_hash and t.type_hash.startswith("RIHS01_") for t in m.topics)
    assert m.files and m.files[0].message_count == 220


@pytest.mark.parametrize("text", ["::: not yaml :::\n  - [", "just: a dict\n", "- a list\n"])
def test_parse_bad_metadata(tmp_path: Path, text: str) -> None:
    p = tmp_path / "metadata.yaml"
    p.write_text(text)
    with pytest.raises(InvalidInputError):
        parse_metadata(p)


@pytest.mark.parametrize(("name", "kind", "fmt", "nfiles"), [
    ("jazzy_mcap", InputKind.BAG_DIRECTORY, StorageFormat.MCAP, 1),
    ("jazzy_sqlite", InputKind.BAG_DIRECTORY, StorageFormat.SQLITE3, 1),
    ("split_sqlite", InputKind.BAG_DIRECTORY, StorageFormat.SQLITE3, 2),
    ("mcap_no_schema.mcap", InputKind.MCAP_FILE, StorageFormat.MCAP, 1),
    ("foxy_sqlite/foxy_sqlite_0.db3", InputKind.SQLITE_FILE, StorageFormat.SQLITE3, 1),
])
def test_detect_kinds(fx: Path, name: str, kind: InputKind, fmt: StorageFormat,
                      nfiles: int) -> None:
    d = detect(fx / name)
    assert (d.kind, d.storage_format, len(d.storage_files)) == (kind, fmt, nfiles)


def test_detect_file_in_split_bag_warns(fx: Path) -> None:
    d = detect(fx / "split_sqlite" / "split_sqlite_1.db3")
    assert [i.code for i in d.issues] == ["part_of_bag_directory"]


def test_detect_uses_content_not_extension(fx: Path, tmp_path: Path) -> None:
    renamed = tmp_path / "recording.bin"
    shutil.copy(fx / "mcap_no_schema.mcap", renamed)
    assert detect(renamed).storage_format is StorageFormat.MCAP
    fake = tmp_path / "fake.mcap"
    fake.write_text("hello")
    with pytest.raises(UnsupportedFormatError):
        detect(fake)


def test_detect_rejects_non_bag_sqlite(tmp_path: Path) -> None:
    db = tmp_path / "other.db3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE people(name TEXT)")
    con.commit()
    con.close()
    assert sniff_file(db) is StorageFormat.UNKNOWN
    with pytest.raises(UnsupportedFormatError, match="not a rosbag2"):
        detect(db)


def test_detect_rejects_ros1(tmp_path: Path) -> None:
    p = tmp_path / "old.bag"
    p.write_bytes(b"#ROSBAG V2.0\n" + b"\0" * 32)
    with pytest.raises(UnsupportedFormatError, match="ROS 1"):
        detect(p)


def test_detect_missing_path_and_plain_dir(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="does not exist"):
        detect(tmp_path / "nope")
    with pytest.raises(InvalidInputError, match="no metadata.yaml"):
        detect(tmp_path)


def test_detect_dir_without_metadata_hints_at_file(fx: Path, tmp_path: Path) -> None:
    shutil.copy(fx / "mcap_no_schema.mcap", tmp_path / "x.mcap")
    with pytest.raises(InvalidInputError) as ei:
        detect(tmp_path)
    assert ei.value.hint and "x.mcap" in ei.value.hint


def _copy_bag(fx: Path, tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(fx / name, dst)
    return dst


def test_detect_missing_storage_file(fx: Path, tmp_path: Path) -> None:
    bag = _copy_bag(fx, tmp_path, "split_sqlite")
    (bag / "split_sqlite_1.db3").unlink()
    with pytest.raises(InvalidInputError, match="missing: split_sqlite_1.db3"):
        detect(bag)


def test_detect_path_escape_in_metadata(fx: Path, tmp_path: Path) -> None:
    bag = _copy_bag(fx, tmp_path, "foxy_sqlite")
    meta = bag / "metadata.yaml"
    meta.write_text(meta.read_text().replace("- foxy_sqlite_0.db3", "- ../../etc/passwd"))
    with pytest.raises(InvalidInputError, match="outside the bag directory"):
        detect(bag)


def test_detect_storage_mismatch_and_unknown_plugin(fx: Path, tmp_path: Path) -> None:
    bag = _copy_bag(fx, tmp_path, "foxy_sqlite")
    meta = bag / "metadata.yaml"
    meta.write_text(meta.read_text().replace("storage_identifier: sqlite3",
                                             "storage_identifier: mcap"))
    with pytest.raises(InvalidInputError, match="does not look like mcap"):
        detect(bag)
    meta.write_text(meta.read_text().replace("storage_identifier: mcap",
                                             "storage_identifier: hdf5"))
    with pytest.raises(UnsupportedFormatError, match="hdf5"):
        detect(bag)


def test_detect_unlisted_storage_file(fx: Path, tmp_path: Path) -> None:
    bag = _copy_bag(fx, tmp_path, "foxy_sqlite")
    shutil.copy(bag / "foxy_sqlite_0.db3", bag / "stray.db3")
    assert [i.code for i in detect(bag).issues] == ["unlisted_storage_files"]
