"""Build one rosbags type store per bag with explicit, reported precedence.

Precedence for each message type name:

1. **embedded**: the definition stored in the bag (what was actually recorded);
2. **user**: definitions from ``--msg-defs``;
3. **profile**: the built-in ROS distribution type store.

``rosbags.AnyReader`` ignores the default type store as soon as any connection
embeds a definition, which breaks bags that mix embedded and missing definitions.
That is why the type store is assembled here instead.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from bagintel.core.logging import get_logger
from bagintel.core.models import Issue, SchemaSource, Severity, TypeProfileInfo
from bagintel.schemas.builtin_profiles import profile_fielddefs
from bagintel.schemas.custom_definitions import UserDefinitions

log = get_logger("schemas")

SCHEMALESS_TYPE = "__schemaless__"
_IDL_SEP = "=" * 80 + "\n"


@dataclass(frozen=True)
class TypeResolution:
    """How a topic's message type will be decoded."""

    source: SchemaSource
    missing_dependency: str | None = None
    computed_hash: str | None = None


@dataclass
class BuiltTypes:
    """A ready type store plus per-type resolution and the issues found building it."""

    typestore: Any
    resolutions: dict[str, TypeResolution] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)


def parse_embedded(msgtype: str, fmt: str, data: str) -> dict:
    """Parse one connection's embedded definition (``fmt`` is ``"msg"`` or ``"idl"``)."""
    from rosbags.typesys import get_types_from_idl, get_types_from_msg

    if fmt == "msg":
        return dict(get_types_from_msg(data, msgtype))
    types: dict = {}
    if data.startswith(f"{_IDL_SEP}IDL: "):
        for chunk in data.split(_IDL_SEP)[1:]:
            _hdr, idl = chunk.split("\n", 1)
            types.update(get_types_from_idl(idl))
    else:
        types.update(get_types_from_idl(data))
    return types


def build_typestore(
    connections: Iterable[Any],
    profile: TypeProfileInfo,
    user: UserDefinitions | None = None,
) -> BuiltTypes:
    """Assemble the type store for a bag's connections.

    Args:
        connections: rosbags ``Connection`` objects (``msgtype``, ``msgdef``, ``digest``, ``topic``).
        profile: Built-in profile used for types the bag does not embed.
        user: Optional user-supplied definitions.
    """
    from rosbags.interfaces import MessageDefinitionFormat
    from rosbags.typesys import Stores, TypesysError, get_typestore

    conns = list(connections)
    issues: list[Issue] = []
    merged: dict = profile_fielddefs(profile.name)
    sources: dict[str, SchemaSource] = dict.fromkeys(merged, SchemaSource.PROFILE)

    if user:
        merged.update(user.fielddefs)
        sources.update(dict.fromkeys(user.fielddefs, SchemaSource.USER))

    embedded: dict = {}
    for conn in conns:
        if conn.msgdef.format == MessageDefinitionFormat.NONE or not conn.msgdef.data:
            continue
        if conn.msgtype in embedded:
            continue
        fmt = "msg" if conn.msgdef.format == MessageDefinitionFormat.MSG else "idl"
        try:
            types = parse_embedded(conn.msgtype, fmt, conn.msgdef.data)
        except (TypesysError, ValueError, AssertionError) as exc:
            issues.append(Issue(
                Severity.WARNING, "embedded_definition_unparsable",
                f"Embedded {fmt} definition of {conn.msgtype} cannot be parsed ({exc}); "
                "falling back to user/profile definitions.", conn.topic,
            ))
            continue
        for name, definition in types.items():
            embedded.setdefault(name, definition)

    if user:
        for name in sorted(set(user.fielddefs) & set(embedded)):
            if user.fielddefs[name] != embedded[name]:
                issues.append(Issue(
                    Severity.WARNING, "user_definition_ignored",
                    f"The bag embeds its own definition of {name}, which differs from "
                    f"{user.origin[name]}; the embedded definition is used.",
                ))
    merged.update(embedded)
    sources.update(dict.fromkeys(embedded, SchemaSource.EMBEDDED))

    typestore = get_typestore(Stores.EMPTY)
    typestore.register(merged)

    resolutions: dict[str, TypeResolution] = {}
    for conn in conns:
        name = conn.msgtype
        if name in resolutions:
            continue
        if name == SCHEMALESS_TYPE:
            resolutions[name] = TypeResolution(SchemaSource.SCHEMALESS)
            continue
        if name not in merged:
            resolutions[name] = TypeResolution(SchemaSource.MISSING, missing_dependency=name)
            continue
        try:
            computed = typestore.hash_rihs01(name)
        except KeyError as exc:
            resolutions[name] = TypeResolution(SchemaSource.MISSING, missing_dependency=exc.args[0])
            continue
        except Exception as exc:  # noqa: BLE001 - a hash failure must not stop inspection
            log.debug("cannot hash type", extra={"ctx": {"type": name, "error": exc}})
            computed = None
        resolutions[name] = TypeResolution(sources[name], computed_hash=computed)
    return BuiltTypes(typestore, resolutions, issues)
