"""Codex round 8 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from graphify.build import assign_uids, build, legacy_id_note, upgrade_saved_graph
from tests.test_dedup_shrink_refuses_force_write import _error_line, _run, _stub
from tests.test_node_uids import _code, _uid

import graphify.__main__ as mainmod


def _graphify(cwd, *args, env=None):
    return subprocess.run([sys.executable, "-m", "graphify", *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def test_cx8_1_extract_from_the_repos_parent_refuses_a_dedup_merge_of_a_dot_marker_graph(monkeypatch, tmp_path, capsys):
    """[P1] build.py:1761-1762: "`extract <repo>` run from the repo's
    parent: `graph_uid_roots()` resolves a saved `.graphify_root` of `.`
    against the caller's cwd; a pre-uid node with an absolute source_file
    gets a different uid than a fresh extraction; in a two-node graph dedup
    removed one saved concept and the guard reported no loss."

    In process, as the dedup-shrink CLI tests run it: the semantic pass is
    stubbed to emit the two saved concepts again, and dedup merges them."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Notes\nDecisions.\n", encoding="utf-8")
    readme = str(repo / "README.md")
    saved = [{"id": f"readme_decisions_{s}", "label": "Decisions", "file_type": "document", "source_file": readme,
              "source_location": f"L{line}", "_origin": "semantic"} for s, line in (("a", 1), ("b", 2))]
    out = repo / "graphify-out"
    out.mkdir()
    graph = out / "graph.json"
    graph.write_text(json.dumps({"nodes": saved, "links": []}), encoding="utf-8")
    (out / ".graphify_root").write_text(".", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")
    _stub(monkeypatch, saved)
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", "extract", "repo", "--backend", "claude"])
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "readme_decisions_b" in _error_line(err)
    assert [n["id"] for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]] == [n["id"] for n in saved]


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-t): an upgraded pre-#1504 graph keys "
                   "rationale parents on the short AST id; such graphs get the rebuild note")
def test_cx8_2_an_upgraded_pre_1504_rationale_has_the_uid_a_fresh_extraction_gives_it(tmp_path):
    """[P2] build.py:1352-1358: "upgraded pre-#1504 graph hashes short AST
    id `app_alpha` for pkg/app.py as a rationale parent, a fresh extraction
    hashes `pkg_app_alpha`; rationale uids change; dedup merged one of two
    saved rationales and the guard returned no loss."

    The fresh build is the Python extractor's own; the saved graph is its
    pre-#1504 form, every ``pkg_app`` stem spelled ``app``."""
    from graphify.extract import extract

    (tmp_path / "pkg").mkdir()
    source = tmp_path / "pkg" / "app.py"
    source.write_text('def alpha():\n    """Why: retries are bounded."""\n    return 1\n', encoding="utf-8")
    result = extract([source], root=tmp_path)
    G = build([result], root=str(tmp_path))
    fresh = {nid: d["uid"] for nid, d in G.nodes(data=True)}
    assert "pkg_app_rationale_2" in fresh, fresh

    def short(nid):
        return nid.replace("pkg_app", "app", 1)

    nodes = [{**{k: v for k, v in d.items() if k != "uid"}, "id": short(nid)} for nid, d in G.nodes(data=True)]
    links = [{**d, "source": short(u), "target": short(v)} for u, v, d in G.edges(data=True)]
    data = {"nodes": nodes, "links": links}
    upgrade_saved_graph(data, str(tmp_path))
    upgraded = {n["id"]: n["uid"] for n in data["nodes"]}
    assert upgraded["app_rationale_2"] == fresh["pkg_app_rationale_2"]


def test_cx8_3_update_of_a_sibling_gives_a_symbol_one_uid_however_the_sibling_is_spelled(tmp_path):
    """[P2] watch.py:4014-4017: "`update ../sibling` leaves the sibling's
    files relative to the scan root (not rebasable to cwd), but the uid pass
    reads them relative to cwd; `update ../sibling` vs `update <absolute
    sibling>` give a symbol different uids."

    Through the real CLI, each from no graph, from ``here`` beside the
    sibling."""
    here = tmp_path / "here"
    here.mkdir()
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (sibling / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")

    def uids_after(target):
        r = _graphify(here, "update", target, "--no-cluster")
        assert r.returncode == 0, r.stderr
        graphs = [p for p in (here / "graphify-out" / "graph.json", sibling / "graphify-out" / "graph.json") if p.exists()]
        assert len(graphs) == 1, graphs
        uids = {n["id"]: n.get("uid") for n in json.loads(graphs[0].read_text(encoding="utf-8"))["nodes"]}
        for leftover in graphs[0].parent.iterdir():
            if leftover.is_file():
                leftover.unlink()  # the next run starts from no graph
        return uids

    relative = uids_after("../sibling")
    assert "a_alpha" in relative, relative
    assert relative == uids_after(str(sibling))


def test_cx8_4_a_list_valued_mcp_kind_does_not_abort_the_legacy_note(tmp_path):
    """[P2] build.py:2316-2317: "saved L1 node with `metadata: {"mcp_kind":
    []}` loads in build_from_json, but `legacy_id_note()` ->
    `_has_global_id()` raises TypeError, aborting extract/update/merge." """
    from graphify.build import build_from_json

    node = {"id": "cfg", "label": "cfg.json", "file_type": "code", "source_file": "cfg.json",
            "source_location": "L1", "metadata": {"mcp_kind": []}}
    assert build_from_json({"nodes": [dict(node)], "links": []}).number_of_nodes() == 1
    assert legacy_id_note([node], tmp_path / "graphify-out" / "graph.json") is None


def _shared_out_update(tmp_path, env):
    """``update src`` from ``tmp_path`` with an absolute ``GRAPHIFY_OUT``:
    the graph it writes, its uids stripped (a graph saved before uids)."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src", "--no-cluster", env=env)
    assert r.returncode == 0, r.stderr
    graph = Path(env["GRAPHIFY_OUT"]) / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid")
    return graph, data


def test_cx8_5_a_subfolder_graph_whose_first_stored_paths_are_deleted_keeps_a_survivors_uid(tmp_path):
    """[P2] build.py:1734-1742: "pre-uid subfolder graph from `update src`
    with absolute GRAPHIFY_OUT: the first 32 distinct stored paths all refer
    to deleted files, later ones exist; `_stored_paths_base()` never sees a
    live path; a surviving file gets a different uid than a fresh build."

    Decision D-t: the upgrade reads no stored path; it takes the scan root
    and path base ``update src`` gives its fresh records (``src`` and the
    cwd). The graph is the CLI's own; 32 nodes of deleted files go before
    it. (The update itself still evicts app.py's saved semantic nodes in
    this layout: its own stored-path anchor,
    ``_StoredSourcePaths._anchors_stored_sources``, samples 25 paths, a
    known limit it documents.)"""
    env = {**os.environ, "GRAPHIFY_OUT": str(tmp_path / "shared-out")}
    _, data = _shared_out_update(tmp_path, env)
    by_id = {n["id"]: n for n in data["nodes"]}
    assert by_id["app_alpha"]["source_file"] == "src/app.py", by_id
    gone = [{**_code(f"gone{i}_run", source=f"src/gone{i}.py"), "source_location": "L2"} for i in range(32)]
    data["nodes"][:0] = gone
    upgrade_saved_graph(data, str(tmp_path / "src"), relative_to=str(tmp_path))
    upgraded = {n["id"]: n["uid"] for n in data["nodes"]}
    fresh = [_code("app_alpha", source="app.py")]
    assign_uids(fresh, [], str(tmp_path / "src"))
    assert upgraded["app_alpha"] == fresh[0]["uid"] == _uid("app.py", "code", "app_alpha")


def test_cx8_6_a_subfolder_graph_with_an_absolute_out_is_not_noted_as_pre_1504(tmp_path):
    """[P3] build.py:2316-2317: "`update src` with absolute GRAPHIFY_OUT
    stores `src/app.py` with current id `app`; `legacy_id_note()` ignores
    the inferred stored-path base and mislabels it as pre-#1504."

    Decision D-t: the update reads the note with its own offset (``src``)."""
    env = {**os.environ, "GRAPHIFY_OUT": str(tmp_path / "shared-out")}
    graph, data = _shared_out_update(tmp_path, env)
    files = {n["id"]: n["source_file"] for n in data["nodes"] if n.get("source_location") == "L1"}
    assert files.get("app") == "src/app.py", files
    graph.write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "src" / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")  # so it loads
    r = _graphify(tmp_path, "update", "src", "--no-cluster", env=env)
    assert r.returncode == 0, r.stderr
    assert "short node ids" not in r.stderr, r.stderr


def test_cx8_7_a_scan_root_at_a_filesystem_root_keys_files_relative_to_it():
    """[P3] build.py:1201-1203: "scan root is a filesystem root (`E:/` or
    `/`): appending `/` makes the containment check look for `E://`, so the
    uid includes the absolute path."

    A root of a drive (or ``/``) under a folder that does not exist, so
    nothing on disk is read."""
    anchor = "Z:/" if os.name == "nt" else "/"
    source = Path(anchor, "graphify-cx8-7-missing", "a.py").as_posix()
    nodes = [_code("a_run", source=source)]
    assign_uids(nodes, [], anchor)
    assert nodes[0]["uid"] == _uid("graphify-cx8-7-missing/a.py", "code", "a_run")


def _app_src(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    return src


def _strip_uids(graph):
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid", None)
    graph.write_text(json.dumps(data), encoding="utf-8")


def test_cx8_extra_extract_upgrades_an_update_graph_as_a_fresh_build(monkeypatch, tmp_path, capsys):
    """Coordinator check of D-t's extract offset: from the parent,
    ``update src`` stores ``src/app.py``; with its uids stripped,
    ``extract src`` upgrades the saved graph from the root ``src`` with no
    offset, so the saved ``app_alpha`` keys on ``src/app.py`` and gets
    another uid than the fresh record of the same file (``app.py``), and
    the file node ``app`` is noted as a pre-#1504 short id."""
    import graphify.build as builder

    src = _app_src(tmp_path)
    r = _graphify(tmp_path, "update", "src", "--no-cluster")
    assert r.returncode == 0, r.stderr
    graph = src / "graphify-out" / "graph.json"
    _strip_uids(graph)
    (src / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")
    upgraded = {}
    upgrade = builder.upgrade_saved_graph

    def capture(data, root, **kwargs):
        upgrade(data, root, **kwargs)
        upgraded.update({n["id"]: n.get("uid") for n in data["nodes"]})

    monkeypatch.setattr(builder, "upgrade_saved_graph", capture)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")
    _stub(monkeypatch, [])
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", "extract", "src", "--backend", "claude"])
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert upgraded.get("app_alpha") == _uid("app.py", "code", "app_alpha"), upgraded
    assert "short node ids" not in err, err


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-u): extract writes an absolute "
                   ".graphify_root, which update with an absolute GRAPHIFY_OUT also writes over cwd-relative "
                   "paths, so the marker cannot say which base the saved paths use; the upgrade takes the run's own")
def test_cx8_extra_update_upgrades_an_extract_graph_as_a_fresh_build(monkeypatch, tmp_path):
    """Coordinator check of D-t's update path base, the reverse order:
    ``extract src`` from the parent stores ``app.py`` (scan-root relative);
    with its uids stripped, ``update src`` upgrades it relative to the cwd,
    so the saved ``app_alpha`` (not re-extracted) and a semantic concept of
    app.py get other uids than a fresh build gives them."""
    src = _app_src(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")
    _stub(monkeypatch, [])
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", "extract", "src", "--backend", "claude", "--no-cluster"])
    assert _run() in (None, 0)
    graph = src / "graphify-out" / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert {n["source_file"] for n in data["nodes"]} == {"app.py"}
    _strip_uids(graph)
    data = json.loads(graph.read_text(encoding="utf-8"))
    data["nodes"].append({"id": "app_retry_policy", "label": "Retry policy", "file_type": "concept",
                          "source_file": "app.py", "source_location": "L1", "_origin": "semantic"})
    graph.write_text(json.dumps(data), encoding="utf-8")
    (src / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")  # app.py is not re-extracted
    r = _graphify(tmp_path, "update", "src", "--no-cluster")
    assert r.returncode == 0, r.stderr
    uids = {n["id"]: n.get("uid") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]}
    assert uids["app_alpha"] == _uid("app.py", "code", "app_alpha"), uids
    assert uids["app_retry_policy"] == _uid("app.py", "concept", "app_retry_policy"), uids
