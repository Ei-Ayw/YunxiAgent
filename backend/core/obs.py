"""F0: 跨轨道日志标签,5 条轨道 grep 一眼可辨。"""
from __future__ import annotations

_TRACK_PREFIX = {
    "P1": "P1-TOOLING",
    "P2": "P2-RETRIEVAL",
    "P3": "P3-OBS",
    "P4": "P4-FLYWHEEL",
    "P5": "P5-FRONTEND",
}


def track_name(track: str) -> str:
    if track not in _TRACK_PREFIX:
        raise ValueError(f"未知 track: {track},允许: {list(_TRACK_PREFIX)}")
    return f"[{_TRACK_PREFIX[track]}]"


def fmt_track(track: str, msg: str) -> str:
    return f"{track_name(track)} {msg}"