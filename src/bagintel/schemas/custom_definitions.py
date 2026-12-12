"""Load user-supplied ROS 2 message definitions (``.msg`` and ``.idl``).

Expected layout, as in a ROS package source tree or an install's ``share`` folder::

    <folder>/<package_name>/msg/<TypeName>.msg
    <folder>/<package_name>/msg/<TypeName>.idl

``.idl`` files may sit anywhere below ``folder`` (the type name comes from the IDL
modules), so rosidl-generated ``srv``/``action`` IDL works too. A type that has both a
``.msg`` and an ``.idl`` file must define the same fields. Several packages may sit side by
side. ``.srv``/``.action`` files are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from bagintel.core.errors import InvalidInputError, SchemaDefinitionError


@dataclass(frozen=True)
class UserDefinitions:
    """Parsed user definitions: rosbags field definitions plus their origin files."""

    fielddefs: dict
    origin: dict[str, Path]  # type name -> file

    @property
    def type_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.fielddefs))


_PREPROCESSOR = re.compile(r"(?m)^[ \t]*#.*$")


def load_definitions(folder: Path) -> UserDefinitions:
    """Parse every ``.msg``/``.idl`` file under ``folder``.

    Raises:
        InvalidInputError: If ``folder`` is not a directory.
        SchemaDefinitionError: If a file is misplaced, unparsable or no definitions exist.
    """
    from rosbags.typesys import TypesysError, get_types_from_idl, get_types_from_msg

    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise InvalidInputError(f"Message definition folder {folder} is not a directory.")
    fielddefs: dict = {}
    origin: dict[str, Path] = {}
    for path in sorted(p for p in folder.rglob("*") if p.suffix in (".msg", ".idl")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise SchemaDefinitionError(f"Cannot read {path}: {exc}") from exc
        try:
            if path.suffix == ".idl":
                # rosidl-generated .idl files start with #include lines, which the rosbags
                # parser rejects. Included types are loaded from their own files.
                types = get_types_from_idl(_PREPROCESSOR.sub("", text))
            else:
                if path.parent.name != "msg" or path.parent == folder:
                    raise SchemaDefinitionError(
                        f"{path} is not inside a '<package>/msg/' folder, so its package name "
                        "is unknown.",
                        hint=f"Move it to {folder}/<package_name>/msg/{path.name}.",
                    )
                pkg = path.parent.parent.name
                types = get_types_from_msg(text, f"{pkg}/msg/{path.stem}")
        except TypesysError as exc:
            raise SchemaDefinitionError(f"Cannot parse {path}: {exc}") from exc
        for name, definition in types.items():
            if name in fielddefs and fielddefs[name] != definition:
                raise SchemaDefinitionError(
                    f"Type {name} is defined differently in {origin[name]} and {path}."
                )
            fielddefs[name] = definition
            origin.setdefault(name, path)
    if not fielddefs:
        raise SchemaDefinitionError(
            f"No .msg or .idl definitions found under {folder}.",
            hint="Expected <folder>/<package_name>/msg/<TypeName>.msg",
        )
    return UserDefinitions(fielddefs, origin)
