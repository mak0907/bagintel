"""Bounded, deterministic downsampling of time series for plots.

At most ``max_points`` samples are kept. When the buffer fills, every other sample
is dropped and only every ``stride``-th new sample is kept, so memory stays bounded and
the kept samples are spread evenly over the whole recording.
"""

from __future__ import annotations

import numpy as np

DEFAULT_MAX_POINTS = 20_000


class BoundedSeries:
    """Columns of floats plus an integer ns time column ``t_ns``."""

    def __init__(self, names: tuple[str, ...], max_points: int = DEFAULT_MAX_POINTS) -> None:
        if max_points < 2:
            raise ValueError("max_points must be >= 2")
        self.names = names
        self.max_points = max_points
        self._t: list[int] = []
        self._cols: list[list[float]] = [[] for _ in names]
        self._stride = 1
        self._seen = 0

    def add(self, t_ns: int, *values: float) -> None:
        if len(values) != len(self.names):
            raise ValueError("wrong number of values")
        keep = self._seen % self._stride == 0
        self._seen += 1
        if not keep:
            return
        if len(self._t) >= self.max_points:
            self._t = self._t[::2]
            self._cols = [c[::2] for c in self._cols]
            self._stride *= 2
            if (self._seen - 1) % self._stride:
                return
        self._t.append(t_ns)
        for col, v in zip(self._cols, values, strict=True):
            col.append(float(v))

    @property
    def total_samples(self) -> int:
        return self._seen

    def arrays(self) -> dict[str, np.ndarray]:
        """``{"t_ns": int64 array, name: float64 array, ...}``."""
        out = {"t_ns": np.asarray(self._t, dtype=np.int64)}
        out.update({n: np.asarray(c, dtype=np.float64) for n, c in zip(self.names, self._cols,
                                                                         strict=True)})
        return out
