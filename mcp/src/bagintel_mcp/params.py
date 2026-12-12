"""Parameter types shared by the tools, so every tool describes them the same way.

The descriptions end up in each tool's input schema: they are written for a model.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

BagPath = Annotated[str, Field(
    description="The bag: a rosbag2 directory (containing metadata.yaml), a .mcap file or "
    "a .db3 file. Use an absolute path; ~ is expanded. Relative paths are resolved "
    "against the server's working directory.")]

Topic = Annotated[str, Field(
    description="Topic name exactly as recorded, e.g. /odom (see list_topics).")]

Topics = Annotated[list[str] | None, Field(
    description="Only these topics, e.g. [\"/odom\", \"/imu\"]. Default: every topic. "
    "Narrowing is faster and gives a smaller result.")]

StartS = Annotated[float | None, Field(
    ge=0, description="Window start in seconds after the bag start (log time). "
    "Default: the bag start.")]

EndS = Annotated[float | None, Field(
    gt=0, description="Window end (exclusive) in seconds after the bag start (log time). "
    "Default: the bag end.")]

RosProfile = Annotated[str | None, Field(
    description="Built-in message-type profile for bags that do not embed their "
    "definitions, e.g. \"foxy\" or \"humble\" (see list_profiles). Default: the bag's "
    "recorded distro, else the default profile. Only needed when a result reports "
    "missing definitions.")]

MsgDefs = Annotated[str | None, Field(
    description="Folder with custom message definitions laid out as "
    "<package>/msg/<Type>.msg (or .idl), for types no profile knows.")]

CheckDecode = Annotated[bool, Field(
    description="Also decode the first message of every topic to prove the definitions "
    "work (reads until each topic has been seen; slower on big bags).")]

DetailLevel = Annotated[Literal["auto", "summary", "full"], Field(
    description="auto (default) = the full result if it fits the server's size budget, "
    "else a summary; summary = key numbers per topic, every issue kept; full = "
    "everything (use with a few topics). A summarized result has an mcp_result object "
    "saying what was left out (including omitted topics) and how to get it.")]
