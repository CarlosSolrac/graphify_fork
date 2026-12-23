"""Speed of the Go same-package widening (known issue 4 in docs/known-issues.md)."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from graphify.watch import _go_package_partners

_EDGES = 400_000
_DROPPED = 2_000
_MAX_RATIO = 10


class _TooSlow(Exception):
    """The ratio is over the limit. The only failure the xfail accepts: a
    wrong result raises AssertionError, which still fails the test."""


@pytest.mark.serial
@pytest.mark.xfail(strict=True, raises=_TooSlow, reason="known issue 4 (docs/known-issues.md): "
                   "_go_package_partners rebuilds `placeholders | dropped` for every stored edge, so its "
                   "cost is edges x dropped names")
def test_go_partner_cost_does_not_multiply_edges_by_dropped_names(tmp_path):
    """400,000 stored edges, and a deleted ``gone.go`` that declared 1 or
    2,000 types. The limit is a ratio of two runs over the same edges, so it
    does not depend on the speed of the machine."""
    if sys.gettrace() is not None or sys.getprofile() is not None:
        pytest.skip("a tracer or profiler slows the loop both runs share, which hides the ratio")
    root = tmp_path.resolve()
    a, b, gone = root / "a.go", root / "b.go", (root / "gone.go").as_posix()
    a.write_text("package ex\n\ntype Keep struct{}\n", encoding="utf-8")
    b.write_text("package ex\n\ntype Child struct {\n\tD0\n}\n", encoding="utf-8")
    edge = {"relation": "calls", "confidence": "EXTRACTED", "_origin": "ast", "source_file": str(b)}
    edges = [{**edge, "source": f"s{i}", "target": f"t{i}"} for i in range(_EDGES - 1)]
    # Last, so every edge is read before b.go is found: it embeds a dropped type.
    edges.append({**edge, "relation": "embeds", "source": "ex_child", "target": "ex_d0"})

    def seconds(dropped):
        nodes = [{"id": f"ex_d{i}", "label": f"D{i}", "source_file": gone} for i in range(dropped)]
        start = time.perf_counter()
        found = _go_package_partners([a], {gone}, [a, b], nodes, edges,
                                     lambda path: Path(path).as_posix(), set())
        elapsed = time.perf_counter() - start
        assert found == [b], (dropped, found)
        return elapsed

    one = min(seconds(1) for _ in range(3))
    many = seconds(_DROPPED)
    if many >= _MAX_RATIO * one:
        raise _TooSlow(f"{_EDGES:,} edges: {one:.3f} s with 1 dropped name, {many:.3f} s with "
                       f"{_DROPPED:,}, ratio {many / one:.1f} (limit {_MAX_RATIO})")
