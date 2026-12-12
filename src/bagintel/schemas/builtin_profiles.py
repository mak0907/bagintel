"""Built-in ROS 2 type-store profiles shipped with rosbags.

A profile supplies standard message definitions for bags that do not embed them
(typical for Foxy-era SQLite bags). Profile names are distro names: ``foxy``, ``jazzy``...
"""

from __future__ import annotations

from bagintel.core.errors import InvalidInputError
from bagintel.core.models import TypeProfileInfo

DEFAULT_PROFILE = "jazzy"


def available_profiles() -> tuple[str, ...]:
    """Names of the ROS 2 profiles the installed rosbags provides, oldest first."""
    from rosbags.typesys import Stores

    return tuple(s.value.removeprefix("ros2_") for s in Stores if s.value.startswith("ros2_"))


def resolve_profile(requested: str | None, bag_distro: str | None) -> TypeProfileInfo:
    """Choose the profile: explicit user choice, else the distro the bag reports, else default.

    The bag's distro is only used when rosbags ships a matching store; it is a choice of
    definitions, not a claim that the distro is supported.

    Raises:
        InvalidInputError: If ``requested`` is not a known profile.
    """
    known = available_profiles()
    if requested:
        name = requested.lower().removeprefix("ros2_")
        if name not in known:
            raise InvalidInputError(
                f"Unknown ROS profile {requested!r}.", hint=f"Choose one of: {', '.join(known)}."
            )
        return TypeProfileInfo(name, "user")
    if bag_distro and bag_distro.lower() in known:
        return TypeProfileInfo(bag_distro.lower(), "bag_metadata")
    return TypeProfileInfo(DEFAULT_PROFILE, "default")


def profile_fielddefs(name: str) -> dict:
    """Field definitions of a profile, in rosbags ``Typesdict`` form."""
    from rosbags.typesys import Stores, get_typestore

    return dict(get_typestore(Stores(f"ros2_{name}")).fielddefs)
