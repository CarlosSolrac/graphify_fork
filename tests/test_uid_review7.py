"""Codex round 7 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from graphify.build import assign_uids, build, dedup_lost_saved_ids, upgrade_saved_graph
from tests.test_uid_review4 import _RICH, _build, _doc, _guides


def test_cx7_1_a_saved_twin_of_an_unmarked_file_node_is_guarded(tmp_path):
    """[P1] build.py:1428-1434: "`guide.md` has an unmarked file node `guide`
    (no node_kind: page) and a semantic twin `guide_doc`; build_from_json
    folds them, but uid assignment skips the fold because the file node lacks
    node_kind page. Saved `guide_doc` gets an id-based uid; a later extract
    emitting only `guide_doc` gives it the page uid; if dedup merges it into
    another concept, the guard misses it."

    As cx5_1, with the file node of a graph built before markdown pages were
    tagged (v0.9.100): label ``guide.md``, no node_kind."""
    (tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")
    unmarked = _doc("guide", "guide.md", "guide.md", _origin="ast")
    twin = _doc("guide_doc", "guide.md", "Guide")
    G, _, _ = _build(tmp_path, [unmarked, twin])
    saved = [{"id": nid, **data} for nid, data in G.nodes(data=True)]
    assert [n["id"] for n in saved] == ["guide_doc"]
    richer = _doc("guide_overview", "guide.md", "Guide", 2, **_RICH)
    _, new, removed = _build(tmp_path, [twin, richer])
    assert "guide_doc" not in dict(new)
    assert dedup_lost_saved_ids(saved, new, removed) == ["guide_doc"]


def test_cx7_2_a_go_type_on_the_package_line_is_not_read_as_a_legacy_file_node(tmp_path):
    """[P2] build.py:2354-2355: "a current pre-uid graph for
    `src/pkg/thing.go` containing `package pkg; type Thing struct{}` has a
    valid `pkg_thing` type node at L1; refusal treats it as a file node and
    rejects the graph as legacy."

    The nodes are the Go extractor's own: the type is ``pkg_thing`` at L1."""
    from pathlib import Path

    from graphify.extract import extract

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    source = tmp_path / "src" / "pkg" / "thing.go"
    source.write_text("package pkg; type Thing struct{}\n", encoding="utf-8")
    result = extract([Path(source)], root=Path(tmp_path))
    G = build([result], root=str(tmp_path))
    nodes = [{"id": nid, **{k: v for k, v in d.items() if k != "uid"}} for nid, d in G.nodes(data=True)]
    located = {n["id"]: n.get("source_location") for n in nodes}
    assert located.get("pkg_thing") == "L1", located
    # D-s: not refused, and every node gets a uid
    data = {"nodes": nodes, "links": []}
    upgrade_saved_graph(data, str(tmp_path))
    assert all(n["uid"].startswith("1:") for n in data["nodes"])


def _dot_marker_graph(tmp_path):
    """A pre-uid graph with a ``.`` marker whose canonical file node
    ``src_thing`` has an absolute source_file."""
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    (project / "src" / "thing.go").write_text("package src\n\nfunc Run() {}\n", encoding="utf-8")
    (project / "graphify-out").mkdir()
    (project / "graphify-out" / ".graphify_root").write_text(".", encoding="utf-8")
    graph = project / "graphify-out" / "graph.json"
    node = {"id": "src_thing", "label": "thing.go", "file_type": "code",
            "source_file": str(project / "src" / "thing.go"), "source_location": "L1", "_origin": "ast"}
    graph.write_text(json.dumps({"directed": False, "multigraph": False, "graph": {}, "nodes": [node],
                                 "links": []}), encoding="utf-8")
    return graph


def test_cx7_3a_merge_graphs_from_the_repos_parent_keeps_a_canonical_absolute_file_id(tmp_path):
    """[P2] build.py:2339-2341: "pre-uid graph with `.` marker and absolute
    source_file `<repo>/src/thing.go`; `global add` or `merge-graphs` run
    from the repo's parent rejects the canonical id `src_thing` as legacy." """
    graph = _dot_marker_graph(tmp_path)
    out = tmp_path / "merged.json"
    r = subprocess.run([sys.executable, "-m", "graphify", "merge-graphs", str(graph), str(graph), "--out", str(out)],
                       cwd=tmp_path, capture_output=True, text=True)
    assert "short node ids" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stderr


def test_cx7_3b_global_add_from_the_repos_parent_keeps_a_canonical_absolute_file_id(tmp_path, monkeypatch):
    """[P2] build.py:2339-2341: as cx7_3a, through ``global add``."""
    import graphify.global_graph as gg

    graph = _dot_marker_graph(tmp_path)
    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    monkeypatch.chdir(tmp_path)
    gg.global_add(graph, "repo")
    assert (gdir / "global-graph.json").exists()


def test_cx7_4_a_short_id_file_node_after_300_canonical_ones_is_upgraded(tmp_path):
    """[P2] build.py:2354-2355: "mixed graph with 300+ canonical file nodes
    before a short-ID file node: the 300-sample misses it, it gets a current
    uid."

    Since D-s that is the contract: every saved node gets a uid, and the
    sampled heuristic only decides the note (here: none)."""
    from graphify.build import legacy_id_note

    canonical = [{"id": f"m{i}", "label": f"m{i}.py", "file_type": "code", "source_file": f"m{i}.py",
                  "source_location": "L1"} for i in range(300)]
    legacy = {"id": "app", "label": "app.py", "file_type": "code", "source_file": "pkg/app.py",
              "source_location": "L1"}
    data = {"nodes": [*canonical, legacy], "links": []}
    graph_path = tmp_path / "graphify-out" / "graph.json"
    assert legacy_id_note(data["nodes"], graph_path) is None
    upgrade_saved_graph(data, str(tmp_path))
    assert data["nodes"][-1]["uid"].startswith("1:")


def _symlinked(tmp_path):
    """``alias.py`` -> ``src/target.py`` in ``tmp_path``; skips where the OS
    refuses the link (Windows without Developer Mode or the privilege)."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "target.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    try:
        os.symlink(os.path.join("src", "target.py"), tmp_path / "alias.py")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")


def test_cx7_5_update_gives_a_symlinked_file_the_uid_extract_gave_it(tmp_path):
    """[P2] watch.py:4012-4016: "in-root symlink `alias.py` ->
    `src/target.py`; `extract` keys the node on alias.py, `update` assigns
    the uid after resolving to src/target.py; different uids for the same
    node."

    Through the real CLI: ``extract --code-only``, then ``update`` from no
    graph, each from the same tree."""
    _symlinked(tmp_path)
    graph = tmp_path / "graphify-out" / "graph.json"

    def uids_after(*args):
        r = subprocess.run([sys.executable, "-m", "graphify", *args], cwd=tmp_path, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        uids = {n["id"]: n.get("uid") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]}
        graph.unlink()
        return uids

    extracted = uids_after("extract", ".", "--code-only", "--no-cluster")
    assert "alias_alpha" in extracted, extracted
    assert uids_after("update", ".", "--no-cluster") == extracted


def test_cx7_6_only_the_alias_dedup_merged_is_a_dedup_loss(tmp_path):
    """[P3] build.py:3426-3429: "three saved ids share a uid; next extraction
    stops emitting one alias while dedup merges a second into the canonical
    survivor; both absent aliases are reported as dedup losses." """
    _guides(tmp_path, "a/b")
    saved = [_doc("guide_topic", "a/b/guide.md", "Topic"), _doc("b_guide_topic", "a/b/guide.md", "Topic"),
             _doc("a_b_guide_topic", "a/b/guide.md", "Topic")]
    assign_uids(saved, [], str(tmp_path))
    assert len({n["uid"] for n in saved}) == 1
    _, new, removed = _build(tmp_path, [_doc("b_guide_topic", "a/b/guide.md", "Topic"),
                                        _doc("a_b_guide_topic", "a/b/guide.md", "Topic", **_RICH)])
    assert [nid for _, nid in removed] == ["b_guide_topic"]
    assert dedup_lost_saved_ids(saved, new, removed) == ["b_guide_topic"]
