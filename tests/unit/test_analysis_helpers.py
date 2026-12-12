from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pytest

from bagintel.analysis.fields import (
    count_nonfinite,
    quaternion_norm,
    wrap_angle,
    yaw_from_quaternion,
)
from bagintel.analysis.sensors import Moments, _expected_beams, _merge
from bagintel.analysis.series import BoundedSeries


@dataclass
class Vec:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


@dataclass
class Item:
    v: Vec = field(default_factory=Vec)


@dataclass
class Msg:
    a: float = 0.0
    vec: Vec = field(default_factory=Vec)
    arr: np.ndarray = field(default_factory=lambda: np.zeros(3))
    ints: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.uint8))
    items: list = field(default_factory=list)
    name: str = ""


def test_count_nonfinite_paths() -> None:
    m = Msg(a=math.inf, vec=Vec(y=math.nan), arr=np.array([1.0, np.nan, np.inf]),
            items=[Item(Vec(z=math.nan)), Item(), Item(Vec(z=-math.inf))])
    assert count_nonfinite(m) == {"a": 1, "vec.y": 1, "arr[]": 2, "items[].v.z": 2}
    assert count_nonfinite(m, frozenset({"arr", "a"})) == {"vec.y": 1, "items[].v.z": 2}
    assert count_nonfinite(Msg()) == {}


def test_angles_and_quaternions() -> None:
    q = (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4))
    assert yaw_from_quaternion(*q) == pytest.approx(math.pi / 2)
    assert wrap_angle(3 * math.pi / 2) == pytest.approx(-math.pi / 2)
    assert quaternion_norm(type("Q", (), {"x": 0, "y": 0, "z": 0, "w": 0.9})) == 0.9


def test_moments_and_batch_merge_match_numpy() -> None:
    rng = np.random.default_rng(1)
    data = rng.normal(5, 2, 1000)
    m = Moments()
    for x in data[:300]:
        m.add(x)
    m.add(math.nan)
    _merge(m, data[300:])
    s = m.stats()
    assert s.count == 1000 and m.nonfinite == 1
    assert s.mean == pytest.approx(data.mean()) and s.std == pytest.approx(data.std())
    assert (s.min, s.max) == (data.min(), data.max())
    assert Moments().stats().mean is None


def test_expected_beams() -> None:
    assert _expected_beams({"angle_min": -math.pi / 2, "angle_max": math.pi / 2,
                            "angle_increment": math.pi / 4}) == 5
    assert _expected_beams({"angle_min": 0.0, "angle_max": 1.0, "angle_increment": 0.0}) is None


def test_bounded_series_is_bounded_and_even() -> None:
    s = BoundedSeries(("v",), max_points=100)
    for i in range(10_000):
        s.add(i, float(i))
    a = s.arrays()
    assert s.total_samples == 10_000
    assert 50 <= a["t_ns"].size <= 100
    steps = np.diff(a["t_ns"])
    assert np.all(steps == steps[0])  # evenly spaced over the whole recording
    assert a["t_ns"][0] == 0 and a["t_ns"][-1] > 9_000
    assert np.array_equal(a["v"], a["t_ns"].astype(float))


def test_bounded_series_small_and_errors() -> None:
    s = BoundedSeries(("a", "b"), max_points=10)
    s.add(1, 1.0, 2.0)
    assert s.arrays()["b"].tolist() == [2.0]
    with pytest.raises(ValueError):
        s.add(2, 1.0)
    with pytest.raises(ValueError):
        BoundedSeries(("a",), max_points=1)
