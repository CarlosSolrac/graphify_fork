"""Codex round 4 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tracemalloc

from graphify.build import assign_uids, build, dedup_lost_saved_ids, take_shrink_accounting
from tests.test_node_uids import _code, _explains, _heading, _rationale

_RICH = {"description": "d", "summary": "s", "tags": ["t"]}


def _guides(tmp_path, *dirs):
    for name in dirs:
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
        (tmp_path / name / "guide.md").write_text("# Guide\n", encoding="utf-8")


def _doc(nid, source, label, line=1, **extra):
    return {"id": nid, "label": label, "file_type": "document", "source_file": source,
            "source_location": f"L{line}", "_origin": "semantic", **extra}


def _page(source="docs/guide.md", nid="docs_guide"):
    return _doc(nid, source, "guide.md", node_kind="page", _origin="ast")


def _build(tmp_path, nodes):
    """Build ``nodes`` under ``tmp_path``; the graph, the ``(id, uid)`` of
    its nodes and the ``(uid, id)`` dedup removed."""
    G = build([{"nodes": [dict(n) for n in nodes], "edges": [], "hyperedges": []}], root=str(tmp_path))
    _, _, removed = take_shrink_accounting(G)
    return G, [(nid, data.get("uid")) for nid, data in G.nodes(data=True)], removed


def test_cx4_1_a_doc_twin_takes_only_its_own_files_page_uid(tmp_path):
    """[P1] build.py:1408-1414: "document-twin uid assignment not scoped to
    file: when docs/guide.md and other/guide.md both emit legacy id
    `guide_doc`, finding a page twin for the first file assigns its UID to
    both records; a build where dedup removed the saved docs/guide.md page
    is allowed by the guard because other/guide.md's node still carries the
    uid." """
    _guides(tmp_path, "docs", "other")
    other = _doc("guide_doc", "other/guide.md", "Other guide notes")
    nodes = [_page(), _doc("guide_doc", "docs/guide.md", "guide.md"), dict(other)]
    assign_uids(nodes, [], str(tmp_path))
    assert nodes[2]["uid"] != nodes[0]["uid"], "other/guide.md's twin took docs/guide.md's page uid"
    # the guard: graph.json holds the page and other/guide.md's node; this
    # run merges the page (and its new twin) into a richer same-label node
    G, _, _ = _build(tmp_path, [_page(), other])
    saved = [{"id": nid, **data} for nid, data in G.nodes(data=True)]
    richer = _doc("docs_guide_x", "docs/guide.md", "guide.md", 2, **_RICH)
    _, new, removed = _build(tmp_path, [_page(), _doc("guide_doc", "docs/guide.md", "guide.md"), other, richer])
    assert "docs_guide" not in dict(new)
    assert dedup_lost_saved_ids(saved, new, removed) == ["docs_guide"]


def test_cx4_2_a_legacy_stem_extraction_stopped_emitting_is_not_dedup_lost(tmp_path):
    """[P2] build.py:3186-3191: "saved raw graph has `guide_topic` and
    `a_b_guide_topic` for a/b/guide.md (same uid); later extraction emits
    `b_guide_topic` + `a_b_guide_topic`; dedup removes only `b_guide_topic`;
    guard wrongly reports `guide_topic` as dedup-lost and refuses, though
    extraction stopped emitting it." """
    _guides(tmp_path, "a/b")
    saved = [_doc("guide_topic", "a/b/guide.md", "Topic"), _doc("a_b_guide_topic", "a/b/guide.md", "Topic")]
    assign_uids(saved, [], str(tmp_path))
    assert saved[0]["uid"] == saved[1]["uid"]
    _, new, removed = _build(tmp_path, [_doc("b_guide_topic", "a/b/guide.md", "Topic"),
                                        _doc("a_b_guide_topic", "a/b/guide.md", "Topic", **_RICH)])
    assert [nid for _, nid in removed] == ["b_guide_topic"]
    assert dedup_lost_saved_ids(saved, new, removed) == []


def test_cx4_3_a_saved_doc_node_keeps_its_uid_when_a_page_twin_arrives(tmp_path):
    """[P2] build.py:2368-2370: "semantic-only `docs_guide_doc` gets an
    id-based uid; a later build adds AST page `docs_guide`; fold keeps
    `docs_guide_doc` but overwrites its uid with the page's." """
    _guides(tmp_path, "docs")
    G1, _, _ = _build(tmp_path, [_doc("docs_guide_doc", "docs/guide.md", "Guide notes")])
    persisted = {"id": "docs_guide_doc", **G1.nodes["docs_guide_doc"]}
    G2, _, _ = _build(tmp_path, [persisted, _page()])
    assert list(G2.nodes) == ["docs_guide_doc"]
    assert G2.nodes["docs_guide_doc"]["uid"] == persisted["uid"]


def test_cx4_4_a_shared_out_subfolder_graph_gets_no_uid_from_cluster_only_and_its_own_from_update(tmp_path):
    """[P2] build.py:1625-1628: "with absolute GRAPHIFY_OUT, `graphify update
    src` stores `src/app.py` relative to invocation dir but writes an
    absolute marker pointing at scan root `src`; cluster-only upgrading that
    legacy graph anchors stored path under src again -> different uid than
    a fresh build of the same file."

    Decision D-t: cluster-only gives no uid; the next ``update src`` gives
    the saved nodes it does not re-extract the uids of a fresh build."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    out = tmp_path / "shared-out"
    env = {**os.environ, "GRAPHIFY_OUT": str(out)}

    def graphify(*args):
        result = subprocess.run([sys.executable, "-m", "graphify", *args], cwd=tmp_path, env=env,
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stderr

    graphify("update", "src", "--no-cluster")
    graph = out / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert {n["source_file"] for n in data["nodes"]} == {"src/app.py"}
    assert os.path.isabs((out / ".graphify_root").read_text(encoding="utf-8").strip())
    fresh = {n["id"]: n["uid"] for n in data["nodes"]}
    for node in data["nodes"]:
        node.pop("uid")
    graph.write_text(json.dumps(data), encoding="utf-8")
    graphify("cluster-only", "src", "--no-viz", "--no-label")
    assert {n["id"]: n.get("uid") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]} == dict.fromkeys(fresh)
    (src / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")  # app.py is not re-extracted
    graphify("update", "src", "--no-cluster")
    upgraded = {n["id"]: n["uid"] for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]}
    assert {k: upgraded[k] for k in fresh} == fresh


def test_cx4_5_a_rationale_keeps_its_uid_when_a_same_text_one_joins_an_earlier_twin_heading():
    """[P2] build.py:1323-1329: "two sibling headings named `Notes`; a
    rationale attached to the second heading changes uid when an identically
    worded rationale is later added to the first." """
    def why(nid, line):
        return _rationale(nid, "Why", line, source="README.md")

    before = [_heading("readme_notes", "Notes", 1), _heading("readme_notes_5", "Notes", 5), why("why_b", 6)]
    assign_uids(before, [_explains("why_b", "readme_notes_5")], None)
    after = [_heading("readme_notes", "Notes", 1), why("why_a", 2), _heading("readme_notes_5", "Notes", 5),
             why("why_b", 6)]
    assign_uids(after, [_explains("why_a", "readme_notes"), _explains("why_b", "readme_notes_5")], None)
    assert after[3]["uid"] == before[2]["uid"]


def _chain_peak_mib(length):
    nodes = [_rationale(f"r{i}", f"Why {i}", i + 2) for i in reversed(range(length))] + [_code("a_run")]
    edges = [_explains("r0", "a_run")] + [_explains(f"r{i}", f"r{i - 1}") for i in range(1, length)]
    tracemalloc.start()
    try:
        assign_uids(nodes, edges, None)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak / 2**20


def test_cx4_6_a_long_rationale_chain_keys_in_linear_memory():
    """[P3] build.py:1313-1320: "chain of 3,000 `rationale_for` links ->
    assign_uids uses ~331 MiB traced (quadratic)." """
    # Lowest of three: pathlib interns path parts, and now and then Python
    # rebuilds its whole interned-string table during a run, a one-off block
    # tracemalloc adds to that run's peak.
    small, large = (min(_chain_peak_mib(length) for _ in range(3)) for length in (1000, 2000))
    assert large < 3 * small, f"peak {small:.1f} MiB at 1,000 links, {large:.1f} MiB at 2,000"
    assert _chain_peak_mib(3000) < 50
