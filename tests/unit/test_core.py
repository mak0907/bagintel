from __future__ import annotations

import json
from pathlib import Path

import pytest

from bagintel.core.errors import (
    BagReadError,
    InvalidInputError,
    SchemaDefinitionError,
    UnsupportedFormatError,
)
from bagintel.core.models import (
    DecodeStatus,
    Issue,
    MessageRecord,
    Severity,
    to_jsonable,
)
from bagintel.core.paths import safe_join
from bagintel.core.timefmt import human_bytes, human_duration, iso_utc


def test_safe_join_accepts_inside(tmp_path: Path) -> None:
    assert safe_join(tmp_path, "a/b.db3") == (tmp_path / "a" / "b.db3").resolve()


@pytest.mark.parametrize("rel", ["../x.db3", "a/../../x.db3", "/etc/passwd"])
def test_safe_join_rejects_escape(tmp_path: Path, rel: str) -> None:
    with pytest.raises(InvalidInputError):
        safe_join(tmp_path, rel)


def test_safe_join_rejects_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    bag = tmp_path / "bag"
    bag.mkdir()
    (bag / "link").symlink_to(outside)
    with pytest.raises(InvalidInputError):
        safe_join(bag, "link/x.db3")


def test_iso_utc_keeps_nanoseconds() -> None:
    assert iso_utc(1_700_000_000_123_456_789) == "2023-11-14T22:13:20.123456789Z"
    assert iso_utc(None) is None


def test_human_formats() -> None:
    assert human_duration(1_500_000_000) == "1.500s"
    assert human_duration(443_882_226_956) == "7m 23.882s"
    assert human_duration(3_725_000_000_000) == "1h 02m 05.000s"
    assert human_bytes(236_000_000) == "236.0 MB"
    assert human_bytes(512) == "512 B"


def test_to_jsonable_keeps_int_ns_and_drops_payload() -> None:
    rec = MessageRecord("/t", "x/msg/Y", 1_791_967_921_784_724_908, None, None, b"\x00\x01")
    data = to_jsonable(rec)
    assert data["log_time_ns"] == 1_791_967_921_784_724_908
    assert "raw_data" not in data
    json.dumps(data)
    assert to_jsonable(Issue(Severity.WARNING, "c", "m")) == {
        "severity": "warning", "code": "c", "message": "m", "topic": None}
    assert to_jsonable(DecodeStatus.DECODED) == "decoded"


def test_error_exit_codes() -> None:
    assert InvalidInputError("x").exit_code == 3
    assert UnsupportedFormatError("x").exit_code == 3
    assert SchemaDefinitionError("x").exit_code == 3
    assert BagReadError("x").exit_code == 4
    assert InvalidInputError("x", hint="h").hint == "h"


def test_gui_dependency_hint(monkeypatch) -> None:
    import importlib.util

    import pytest

    from bagintel.core.errors import InvalidInputError
    from bagintel.gui.app import check_gui_dependencies

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: None if name == "PySide6" else real(name, *a))
    with pytest.raises(InvalidInputError) as exc:
        check_gui_dependencies()
    assert '"bagintel[gui]"' in exc.value.hint and "[all]" not in exc.value.hint
