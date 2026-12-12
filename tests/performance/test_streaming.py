"""Guards against accidental full-bag materialisation (generous, non-flaky thresholds)."""

from __future__ import annotations

import time
import tracemalloc
from pathlib import Path

import pytest
from rosbags.rosbag2 import StoragePlugin, Writer
from rosbags.typesys import Stores, get_typestore

from bagintel.services.rates import analyze_rates

N = 100_000
PAYLOAD = 2_000  # bytes per message -> ~200 MB if materialised


@pytest.fixture(scope="module")
def big_bag(tmp_path_factory: pytest.TempPathFactory) -> Path:
    ts = get_typestore(Stores.ROS2_JAZZY)
    T = ts.types
    out = tmp_path_factory.mktemp("perf") / "big_mcap"
    import numpy as np

    data = np.zeros(PAYLOAD, dtype=np.uint8)
    with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        c = w.add_connection("/blob", "sensor_msgs/msg/CompressedImage", typestore=ts)
        for i in range(N):
            t = 1_700_000_000_000_000_000 + i * 1_000_000
            hdr = T["std_msgs/msg/Header"](
                stamp=T["builtin_interfaces/msg/Time"](sec=t // 10**9, nanosec=t % 10**9),
                frame_id="cam")
            msg = T["sensor_msgs/msg/CompressedImage"](header=hdr, format="jpeg", data=data)
            w.write(c, t, ts.serialize_cdr(msg, "sensor_msgs/msg/CompressedImage"))
    return out


def test_rates_streams_with_bounded_memory(big_bag: Path) -> None:
    tracemalloc.start()
    t0 = time.perf_counter()
    r = analyze_rates(big_bag)
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    (t,) = r.topics
    assert t.log_time.count == t.header_time.count == N
    assert t.log_time.median_rate_hz == pytest.approx(1000.0)
    # Two exact period buffers of 8 B x N = 1.6 MB, plus reader overhead. Materialising
    # the payloads would need ~200 MB.
    assert peak < 60 * 1024 * 1024, f"peak traced memory {peak / 1e6:.1f} MB"
    assert N / elapsed > 10_000, f"throughput {N / elapsed:.0f} msg/s"


def test_export_streams_with_bounded_memory(big_bag: Path, tmp_path: Path) -> None:
    """Python-side buffering of a binary Parquet export stays near the chunk budget.

    (tracemalloc does not see Arrow's C++ allocations; those are bounded by the same chunk.)
    """
    pytest.importorskip("pyarrow")
    from bagintel.services.export import ExportSpec, export_topics

    tracemalloc.start()
    (res,) = export_topics(big_bag, [ExportSpec("/blob", tmp_path / "b.parquet", "parquet",
                                                ("header.stamp", "data"), include_binary=True)])
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert res.rows == N
    assert peak < 60 * 1024 * 1024, f"peak traced memory {peak / 1e6:.1f} MB"
