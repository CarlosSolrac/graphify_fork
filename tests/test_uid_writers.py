"""Every writer of a project's graph.json leaves every node with a stable
uid (#3774).

The shrink guard compares saved and new nodes by uid, upgrading a saved
graph that predates uids on load. Each writer is driven once here; several
start from a graph that predates uids, which the writer must upgrade, and a
graph with pre-#1504 short ids, which every writer accepts with one rebuild
note (decision D-s). The merge driver, merge-graphs and the global graph combine
graphs away from their scan roots: they keep the uids nodes carry and give
none (decision D-r), so no uid depends on the cwd or a prefixed id;
cluster-only knows no scan root either, and does the same (decision D-t).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from graphify.watch import _rebuild_code

PYTHON = sys.executable


def _run(args, cwd):
    return subprocess.run([PYTHON, "-m", "graphify"] + args, cwd=cwd, capture_output=True, text=True)


def _assert_uids(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    missing = [n.get("id") for n in data["nodes"] if not str(n.get("uid", "")).startswith("1:")]
    assert data["nodes"] and not missing, f"{path.name}: nodes without a uid: {missing}"
    return data


def _corpus(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text(
        "import requests\n\n\ndef alpha():\n    return beta()\n\n\ndef beta():\n    return requests\n",
        encoding="utf-8",
    )
    return root


def _legacy_graph(path: Path, node_ids, source_file: str = "app.py") -> None:
    """A graph.json written before uids: no node carries one."""
    data = {
        "directed": False, "multigraph": False, "graph": {},
        "nodes": [{"id": n, "label": n, "file_type": "code", "source_file": source_file}
                  for n in node_ids],
        "links": [],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _with_uid(path: Path, uid: str) -> None:
    """Give the one node of the graph at ``path`` the uid ``uid``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    data["nodes"][0]["uid"] = uid
    path.write_text(json.dumps(data), encoding="utf-8")


def _uids(path: Path) -> dict:
    """Each node's uid, None for a node with none."""
    return {n["id"]: n.get("uid") for n in json.loads(path.read_text(encoding="utf-8"))["nodes"]}


@pytest.mark.parametrize("no_cluster", [False, True], ids=["clustered", "no-cluster"])
def test_extract_writes_uids(tmp_path, no_cluster):
    corpus = _corpus(tmp_path / "corpus")
    out = tmp_path / "out"
    args = ["extract", str(corpus), "--out", str(out), "--code-only"]
    r = _run(args + (["--no-cluster"] if no_cluster else []), tmp_path)
    assert r.returncode == 0, r.stderr
    _assert_uids(out / "graphify-out" / "graph.json")


@pytest.mark.parametrize("no_cluster", [False, True], ids=["clustered", "no-cluster"])
def test_extract_upgrades_a_graph_without_uids(tmp_path, no_cluster):
    """A second, incremental extract merges the saved graph: its saved nodes
    that predate uids get one too."""
    corpus = _corpus(tmp_path / "corpus")
    out = tmp_path / "out"
    args = ["extract", str(corpus), "--out", str(out), "--code-only"]
    args += ["--no-cluster"] if no_cluster else []
    assert _run(args, tmp_path).returncode == 0
    graph = out / "graphify-out" / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid", None)
    graph.write_text(json.dumps(data), encoding="utf-8")
    (corpus / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")
    r = _run(args, tmp_path)
    assert r.returncode == 0, r.stderr
    _assert_uids(graph)


@pytest.mark.parametrize("no_cluster", [False, True], ids=["clustered", "no-cluster"])
def test_update_writes_uids(tmp_path, no_cluster):
    corpus = _corpus(tmp_path)
    assert _rebuild_code(corpus, no_cluster=no_cluster, acquire_lock=False) is True
    _assert_uids(corpus / "graphify-out" / "graph.json")


@pytest.mark.parametrize("no_cluster", [False, True], ids=["clustered", "no-cluster"])
def test_update_upgrades_a_graph_without_uids(tmp_path, no_cluster):
    corpus = _corpus(tmp_path)
    graph = corpus / "graphify-out" / "graph.json"
    assert _rebuild_code(corpus, no_cluster=no_cluster, acquire_lock=False) is True
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid", None)
    graph.write_text(json.dumps(data), encoding="utf-8")
    (corpus / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")
    assert _rebuild_code(corpus, no_cluster=no_cluster, acquire_lock=False) is True
    _assert_uids(graph)


def test_cluster_only_keeps_the_uids_it_reads_and_gives_none(tmp_path):
    """cluster-only knows no scan root to key a uid from (D-t)."""
    graph = tmp_path / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["app_alpha", "app_beta"])
    _with_uid(graph, "1:00000000000000aa")
    r = _run(["cluster-only", ".", "--no-viz", "--no-label"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert _uids(graph) == {"app_alpha": "1:00000000000000aa", "app_beta": None}


def test_merge_graphs_keeps_the_uids_it_reads_and_gives_none(tmp_path):
    a = tmp_path / "r1" / "graphify-out" / "graph.json"
    b = tmp_path / "r2" / "graphify-out" / "graph.json"
    _legacy_graph(a, ["x"])
    _legacy_graph(b, ["y"])
    _with_uid(b, "1:00000000000000aa")
    out = tmp_path / "merged.json"
    r = _run(["merge-graphs", str(a), str(b), "--out", str(out)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert _uids(out) == {"r1::x": None, "r2::y": "1:00000000000000aa"}


def test_merge_driver_gives_no_uid(tmp_path):
    base, cur, oth = (tmp_path / n for n in ("base.json", "cur.json", "oth.json"))
    _legacy_graph(base, ["a"])
    _legacy_graph(cur, ["a", "b"])
    _legacy_graph(oth, ["a", "c"])
    r = _run(["merge-driver", str(base), str(cur), str(oth)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert _uids(cur) == {"a": None, "b": None, "c": None}


def test_no_cluster_prune_upgrades_a_graph_without_uids(tmp_path):
    """The --no-cluster incremental early exit rewrites graph.json in place."""
    from graphify.cli import _prune_graph_json_sources

    graph = tmp_path / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["keep", "drop"])
    data = json.loads(graph.read_text(encoding="utf-8"))
    data["nodes"][1]["source_file"] = "gone.py"
    graph.write_text(json.dumps(data), encoding="utf-8")
    assert _prune_graph_json_sources(graph, ["gone.py"], str(tmp_path)) == 1
    _assert_uids(graph)


def test_no_cluster_prune_without_a_root_gives_no_uid(tmp_path):
    """No scan root, no uid key (D-t, D-w): the prune still drops, but upgrades nothing."""
    from graphify.cli import _prune_graph_json_sources

    graph = tmp_path / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["keep", "drop"])
    data = json.loads(graph.read_text(encoding="utf-8"))
    data["nodes"][1]["source_file"] = "gone.py"
    graph.write_text(json.dumps(data), encoding="utf-8")
    assert _prune_graph_json_sources(graph, ["gone.py"]) == 1
    assert _uids(graph) == {"keep": None}


def test_global_add_keeps_the_uids_it_reads_and_gives_none(tmp_path, monkeypatch):
    import graphify.global_graph as gg

    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    graph = tmp_path / "repo" / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["x", "y"])
    _with_uid(graph, "1:00000000000000aa")
    gg.global_add(graph, "repo")
    assert _uids(gdir / "global-graph.json") == {"repo::x": "1:00000000000000aa", "repo::y": None}


def test_global_save_keeps_nodes_added_before_uids_without_one(tmp_path, monkeypatch):
    """A global graph written before uids keeps its old repos' nodes, and the
    next save gives them no uid."""
    import graphify.global_graph as gg

    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    _legacy_graph(gdir / "global-graph.json", ["old::x"])
    graph = tmp_path / "repo" / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["y"])
    gg.global_add(graph, "repo")
    assert _uids(gdir / "global-graph.json") == {"old::x": None, "repo::y": None}


def test_cx2_3_update_uids_do_not_depend_on_the_scan_path_spelling(tmp_path, monkeypatch):
    """[P2] ``graphify update src`` from the repo root stores source_file as
    ``src/app.py``; ``update <abs src>`` (and ``extract src``) as ``app.py``.
    One symbol must keep one uid either way."""
    import shutil

    src = _corpus(tmp_path / "src")
    graph = src / "graphify-out" / "graph.json"
    monkeypatch.chdir(tmp_path)
    assert _rebuild_code(Path("src"), no_cluster=True, acquire_lock=False) is True
    relative = {n["label"]: n["uid"] for n in _assert_uids(graph)["nodes"]}
    shutil.rmtree(src / "graphify-out")
    assert _rebuild_code(src.resolve(), no_cluster=True, acquire_lock=False) is True
    absolute = {n["label"]: n["uid"] for n in _assert_uids(graph)["nodes"]}
    assert relative == absolute


def test_cx3_4_cluster_only_gives_a_subfolder_graph_no_uid(tmp_path):
    """[P2] a legacy ``graphify update src`` run from the repo root stored
    ``src/app.py`` and the marker ``src``. cluster-only gives its node no
    uid, from any cwd (D-t); ``update src`` keys it from the scan root."""
    src = _corpus(tmp_path / "src")
    graph = src / "graphify-out" / "graph.json"
    _legacy_graph(graph, ["app_alpha"], source_file="src/app.py")
    (graph.parent / ".graphify_root").write_text("src", encoding="utf-8")
    r = _run(["cluster-only", "src", "--no-viz", "--no-label"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert list(_uids(graph).values()) == [None]


# ── a legacy short-ID graph (pre-#1504) is upgraded, with a rebuild note (D-s) ──


def _legacy_id_graph(path: Path) -> bytes:
    """A graph.json of a pre-#1504 build: pkg/app.py's file node is ``app``
    (now ``pkg_app``). Returns its bytes."""
    nodes = [
        {"id": "app", "label": "app.py", "file_type": "code", "source_file": "pkg/app.py", "source_location": "L1"},
        {"id": "app_alpha", "label": "alpha()", "file_type": "code", "source_file": "pkg/app.py",
         "source_location": "L4"},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"directed": False, "multigraph": False, "graph": {}, "nodes": nodes,
                                "links": [{"source": "app", "target": "app_alpha", "relation": "contains"}]}),
                    encoding="utf-8")
    return path.read_bytes()


def _assert_rebuild_message(stderr: str) -> None:
    """The one rebuild note: short ids, and both rebuilds it offers."""
    notes = [line for line in stderr.splitlines() if "short node ids" in line]
    assert len(notes) == 1, stderr
    assert "graphify extract <path> --force" in notes[0], stderr
    assert "`graphify extract <path> --force --code-only` (no LLM" in notes[0], stderr


def test_cluster_only_rewrites_a_legacy_id_graph_with_a_note_and_no_uid(tmp_path):
    graph = tmp_path / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    r = _run(["cluster-only", ".", "--no-viz", "--no-label"], tmp_path)
    assert r.returncode == 0, r.stderr
    _assert_rebuild_message(r.stderr)
    assert set(_uids(graph).values()) == {None}


def test_merge_graphs_merges_a_legacy_id_graph_with_a_note(tmp_path):
    """merge-graphs gives no uids (D-r): it writes, and notes the rebuild
    once, however many inputs are legacy."""
    a = tmp_path / "r1" / "graphify-out" / "graph.json"
    b = tmp_path / "r2" / "graphify-out" / "graph.json"
    c = tmp_path / "r3" / "graphify-out" / "graph.json"
    _legacy_graph(a, ["x"])
    _legacy_id_graph(b)
    _legacy_id_graph(c)
    out = tmp_path / "merged.json"
    r = _run(["merge-graphs", str(a), str(b), str(c), "--out", str(out)], tmp_path)
    assert r.returncode == 0, r.stderr
    _assert_rebuild_message(r.stderr)
    assert out.exists()


def test_update_upgrades_a_legacy_id_graph_with_a_note(tmp_path, capsys):
    corpus = _corpus(tmp_path)
    graph = corpus / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    assert _rebuild_code(corpus, no_cluster=True, acquire_lock=False) is True
    _assert_rebuild_message(capsys.readouterr().err)
    _assert_uids(graph)


def test_global_add_adds_a_legacy_id_graph_with_a_note(tmp_path, monkeypatch, capsys):
    import graphify.global_graph as gg

    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    graph = tmp_path / "repo" / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    gg.global_add(graph, "repo")
    _assert_rebuild_message(capsys.readouterr().err)
    assert (gdir / "global-graph.json").exists()


def test_global_add_cli_adds_a_legacy_id_graph_with_a_note(tmp_path):
    graph = tmp_path / "repo" / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    r = subprocess.run([PYTHON, "-m", "graphify", "global", "add", str(graph), "--as", "repo"],
                       cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    _assert_rebuild_message(r.stderr)


def test_no_cluster_prune_upgrades_a_legacy_id_graph(tmp_path):
    """The prune runs inside extract, which notes the rebuild itself."""
    from graphify.cli import _prune_graph_json_sources

    graph = tmp_path / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    data = json.loads(graph.read_text(encoding="utf-8"))
    data["nodes"].append({"id": "gone", "label": "gone.py", "file_type": "code", "source_file": "gone.py",
                          "source_location": "L1"})
    graph.write_text(json.dumps(data), encoding="utf-8")
    assert _prune_graph_json_sources(graph, ["gone.py"], str(tmp_path)) == 1
    assert {n["id"] for n in _assert_uids(graph)["nodes"]} == {"app", "app_alpha"}


@pytest.mark.parametrize("no_cluster", [False, True], ids=["clustered", "no-cluster"])
def test_extract_force_code_only_rebuilds_a_legacy_id_graph(tmp_path, no_cluster):
    """D-p: --force --code-only is the user's request to rebuild without the
    LLM. The AST layer is re-extracted with current ids; the carried
    semantic layer keeps its nodes, each given a uid."""
    corpus = tmp_path / "corpus"
    _corpus(corpus / "pkg")
    (corpus / "docs").mkdir()
    (corpus / "docs" / "guide.md").write_text("# Guide\n\nRetry policy.\n", encoding="utf-8")
    out = tmp_path / "out"
    graph = out / "graphify-out" / "graph.json"
    _legacy_id_graph(graph)
    data = json.loads(graph.read_text(encoding="utf-8"))
    data["nodes"].append({"id": "guide_retry", "label": "Retry policy", "file_type": "concept",
                          "source_file": "docs/guide.md", "_origin": "semantic"})
    graph.write_text(json.dumps(data), encoding="utf-8")
    args = ["extract", str(corpus), "--out", str(out), "--code-only", "--force"]
    r = _run(args + (["--no-cluster"] if no_cluster else []), tmp_path)
    assert r.returncode == 0, r.stderr
    nodes = _assert_uids(graph)["nodes"]
    ids = {n["id"] for n in nodes}
    assert "pkg_app" in ids and "app" not in ids, ids
    # the clustered build rekeys the legacy stem; a raw dump never rekeys
    canonical = "guide_retry" if no_cluster else "docs_guide_retry"
    assert [(n["id"], n["label"]) for n in nodes if n.get("source_file") == "docs/guide.md"] == [
        (canonical, "Retry policy")]


def test_merge_driver_merges_legacy_id_graphs_without_uids(tmp_path):
    """The merge driver keeps working on a legacy short-ID graph: it adds no
    uids and notes the rebuild in one line."""
    base, cur, oth = (tmp_path / n for n in ("base.json", "cur.json", "oth.json"))
    for path in (base, cur, oth):
        _legacy_id_graph(path)
    data = json.loads(oth.read_text(encoding="utf-8"))
    data["nodes"].append({"id": "app_beta", "label": "beta()", "file_type": "code",
                          "source_file": "pkg/app.py", "source_location": "L7"})
    oth.write_text(json.dumps(data), encoding="utf-8")
    r = _run(["merge-driver", str(base), str(cur), str(oth)], tmp_path)
    assert r.returncode == 0, r.stderr
    notes = [line for line in r.stderr.splitlines() if "--force" in line]
    assert len(notes) == 1, r.stderr
    merged = json.loads(cur.read_text(encoding="utf-8"))
    assert {n["id"] for n in merged["nodes"]} == {"app", "app_alpha", "app_beta"}
    assert not any("uid" in n for n in merged["nodes"])


def test_merge_driver_notes_a_fully_uid_graph_with_a_short_stem_id_once(tmp_path):
    """D-s: a uid on every node no longer exempts a graph from the note: the
    heuristic reads ``app`` of ``pkg/app.py`` as a short stem, and the merge
    still succeeds."""
    base, cur, oth = (tmp_path / n for n in ("base.json", "cur.json", "oth.json"))
    for path in (base, cur, oth):
        _legacy_id_graph(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        for i, node in enumerate(data["nodes"]):
            node["uid"] = f"1:{i:016x}"
        path.write_text(json.dumps(data), encoding="utf-8")
    r = _run(["merge-driver", str(base), str(cur), str(oth)], tmp_path)
    assert r.returncode == 0, r.stderr
    _assert_rebuild_message(r.stderr)
