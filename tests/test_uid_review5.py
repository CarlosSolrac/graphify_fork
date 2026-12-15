"""Codex round 5 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from graphify.build import assign_uids, build, dedup_lost_saved_ids, upgrade_saved_graph
from tests.test_node_uids import _contains, _explains, _heading
from tests.test_uid_review4 import _RICH, _build, _doc


def test_cx5_1_a_saved_doc_twin_is_guarded_when_a_full_extract_emits_no_page(tmp_path):
    """[P1] build.py:1467-1473: "saved `guide_doc` got the page uid when
    built alongside Markdown page `guide`; a full `extract --force` can emit
    only the semantic `guide_doc`, which then gets an id-based uid; if dedup
    merges it into a different concept, `dedup_lost_saved_ids()` misses the
    saved document and the overwrite is allowed without
    --allow-dedup-shrink." """
    (tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")
    page = _doc("guide", "guide.md", "guide.md", node_kind="page", _origin="ast")
    twin = _doc("guide_doc", "guide.md", "Guide")
    G, _, _ = _build(tmp_path, [page, twin])
    saved = [{"id": nid, **data} for nid, data in G.nodes(data=True)]
    assert [n["id"] for n in saved] == ["guide_doc"]
    richer = _doc("guide_overview", "guide.md", "Guide", 2, **_RICH)
    _, new, removed = _build(tmp_path, [twin, richer])
    assert "guide_doc" not in dict(new)
    assert dedup_lost_saved_ids(saved, new, removed) == ["guide_doc"]


@pytest.mark.xfail(
    strict=True,
    reason="known gap, accepted (decision D-q): a collision-renamed node in a pre-uid graph is unguarded "
    "on the first run that re-extracts its file, if dedup merges it in that run",
)
def test_cx5_2_an_upgraded_collision_renamed_node_is_guarded_when_dedup_merges_it(tmp_path):
    """[P1] build.py:2323-2327: "a pre-uid graph contains a dedup
    collision-renamed node, e.g. `guide_rst_b` for guide.rst after colliding
    with guide.md's `guide_b`. Upgrade hashes `guide_rst_b`; the next
    extraction hashes `guide_b` before dedup renames it. If dedup then merges
    the RST node the guard misses it." """
    def concept(nid, label, source, line=1, **extra):
        return {"id": nid, "label": label, "file_type": "concept", "source_file": source,
                "source_location": f"L{line}", "_origin": "semantic", **extra}

    rst, md = concept("guide_b", "Setup notes", "guide.rst"), concept("guide_b", "Decisions", "guide.md")
    G = build([{"nodes": [dict(rst), dict(md)], "edges": [], "hyperedges": []}], root=str(tmp_path))
    assert "guide_rst_b" in G
    data = {"nodes": [{"id": nid, **{k: v for k, v in d.items() if k != "uid"}} for nid, d in G.nodes(data=True)],
            "links": []}
    upgrade_saved_graph(data, str(tmp_path))
    saved = data["nodes"]
    richer = concept("guide_rst_setup", "Setup notes", "guide.rst", 2, **_RICH)
    _, new, removed = _build(tmp_path, [rst, md, richer])
    assert "guide_rst_b" not in dict(new)
    assert "guide_rst_b" in dedup_lost_saved_ids(saved, new, removed)


def test_cx5_3_a_heading_named_doc_keeps_its_own_uid_in_either_order():
    """[P2] build.py:1465-1473: "a Markdown heading titled `Doc` can have the
    same `readme_doc` id and source file as the semantic document twin; when
    the semantic record is last, `_doc_twin_remap()` selects it but the
    final lookup applies the page uid to both records; reversing input order
    changes the heading's uid." """
    page = {"id": "readme", "label": "README.md", "file_type": "document", "node_kind": "page",
            "source_file": "README.md", "source_location": "L1", "_origin": "ast"}
    heading = {**_heading("readme_doc", "Doc", 3), "_origin": "ast"}
    twin = {"id": "readme_doc", "label": "Readme notes", "file_type": "document", "source_file": "README.md",
            "_origin": "semantic"}
    edges = [_contains("readme", "readme_doc")]
    heading_last = [dict(page), dict(twin), dict(heading)]
    twin_last = [dict(page), dict(heading), dict(twin)]
    assign_uids(heading_last, [dict(e) for e in edges], None)
    assign_uids(twin_last, [dict(e) for e in edges], None)
    assert twin_last[1]["uid"] != twin_last[0]["uid"], "the heading took the page uid"
    assert twin_last[1]["uid"] == heading_last[2]["uid"]


def test_cx5_4_a_legacy_file_node_with_an_absolute_source_is_upgraded(tmp_path):
    """[P2] build.py:2279-2284: "`refuse_legacy_id_graph()` doesn't pass the
    inferred scan root to `graph_has_legacy_ids()`, which skips absolute
    source paths it can't relativize; a pre-#1504 file node `pkg_mod` for
    `<root>/src/pkg/mod.py` (absolute source_file) is upgraded instead of
    refused."

    Moot since D-s: no graph is refused; this one is upgraded like any
    other."""
    root = tmp_path / "proj"
    (root / "src" / "pkg").mkdir(parents=True)
    module = root / "src" / "pkg" / "mod.py"
    module.write_text("def run():\n    pass\n", encoding="utf-8")
    nodes = [{"id": "pkg_mod", "label": "mod.py", "file_type": "code", "source_file": str(module),
              "source_location": "L1", "_origin": "ast"}]
    data = {"nodes": nodes, "links": []}
    upgrade_saved_graph(data, str(root))
    assert data["nodes"][0]["uid"].startswith("1:")


def test_cx5_5_update_of_a_shared_out_subfolder_graph_whose_only_file_was_renamed_is_not_refused(tmp_path):
    """[P2] build.py:1688-1695: "with absolute GRAPHIFY_OUT, `update src`
    saves `src/app.py` with canonical id `app` and an absolute marker for
    `src`; if app.py was the only saved file and has since been renamed,
    `_stored_paths_base()` cannot infer the offset, so the legacy check
    treats the canonical id as pre-#1504 and refuses the update." """
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    out = tmp_path / "shared-out"
    env = {**os.environ, "GRAPHIFY_OUT": str(out)}

    def graphify(*args):
        return subprocess.run([sys.executable, "-m", "graphify", *args], cwd=tmp_path, env=env,
                              capture_output=True, text=True)

    first = graphify("update", "src", "--no-cluster")
    assert first.returncode == 0, first.stderr
    graph = out / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert {n["source_file"] for n in data["nodes"]} == {"src/app.py"}
    assert "app" in {n["id"] for n in data["nodes"]}
    for node in data["nodes"]:
        node.pop("uid")  # a graph saved before uids: the legacy check runs
    graph.write_text(json.dumps(data), encoding="utf-8")
    (src / "app.py").rename(src / "main.py")
    second = graphify("update", "src", "--no-cluster")
    # no graph is refused (D-s), and the update reads the note with its own
    # offset ``src``, so ``app`` of src/app.py is no short stem (D-t)
    assert second.returncode == 0, second.stderr
    assert "short node ids" not in second.stderr, second.stderr
    assert all(n["uid"].startswith("1:") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"])


def _overview_nodes(chapters):
    """One README whose every chapter has an ``Overview`` heading explained
    by a rationale."""
    nodes = [{"id": "readme", "label": "README.md", "file_type": "document", "node_kind": "page",
              "source_file": "README.md", "source_location": "L1"}]
    edges = []
    for i in range(chapters):
        chapter, overview, why = f"readme_chapter_{i}", f"readme_chapter_{i}_overview", f"readme_why_{i}"
        nodes += [_heading(chapter, f"Chapter {i}", 3 * i + 2), _heading(overview, "Overview", 3 * i + 3),
                  {"id": why, "label": "Why this matters", "file_type": "rationale", "source_file": "README.md",
                   "source_location": f"L{3 * i + 4}"}]
        edges += [_contains("readme", chapter), _contains(chapter, overview), _explains(why, overview)]
    return nodes, edges


def _best_seconds(chapters):
    best = float("inf")
    for _ in range(3):
        nodes, edges = _overview_nodes(chapters)
        start = time.perf_counter()
        assign_uids(nodes, edges, None)
        best = min(best, time.perf_counter() - start)
    return best


def test_cx5_6_repeated_heading_rationales_key_in_linear_time():
    """[P3] build.py:1393-1397: "one document repeats heading `Overview`
    under many chapters, each with a rationale; uid assignment is quadratic
    (2,000->4,000 occurrences: 0.64s->2.45s)." """
    small, large = _best_seconds(1000), _best_seconds(2000)
    assert large < 3 * small, f"best of 3: {small:.3f}s at 1,000 chapters, {large:.3f}s at 2,000"

