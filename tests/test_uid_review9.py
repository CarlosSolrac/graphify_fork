"""Codex round 9 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from graphify.build import build, dedup_lost_saved_ids, legacy_id_note
from tests.test_uid_review4 import _RICH, _build, _doc


def _graphify(cwd, *args):
    return subprocess.run([sys.executable, "-m", "graphify", *args], cwd=cwd,
                          capture_output=True, text=True)


def test_cx9_1_a_markdown_typed_doc_twin_takes_its_pages_uid(tmp_path):
    """[P1] build.py:1446-1448: "`assign_uids()` passes the raw
    `file_type` to `_doc_twin_remap()`, so a `guide_doc` emitted as
    `markdown` gets another uid than one emitted as `document`; in a
    two-to-one dedup merge `dedup_lost_saved_ids` returns no lost ids."

    cx5_1's scenario, the fresh twin typed ``markdown`` (an LLM synonym
    assembly folds to ``document``)."""
    (tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")
    page = _doc("guide", "guide.md", "guide.md", node_kind="page", _origin="ast")
    twin = _doc("guide_doc", "guide.md", "Guide")
    G, _, _ = _build(tmp_path, [page, twin])
    saved = [{"id": nid, **data} for nid, data in G.nodes(data=True)]
    assert [n["id"] for n in saved] == ["guide_doc"]
    markdown_twin = {**twin, "file_type": "markdown"}
    richer = _doc("guide_overview", "guide.md", "Guide", 2, **_RICH)
    G2, new, removed = _build(tmp_path, [markdown_twin, richer])
    assert "guide_doc" not in dict(new)
    assert dedup_lost_saved_ids(saved, new, removed) == ["guide_doc"]


def test_cx9_2_update_persists_uids_into_a_compact_clustered_graph_without_them(tmp_path):
    """[P2] watch.py:1910-1911: "for a compact clustered graph without
    uids, `_reconcile_existing_graph` adds uids to the object used as the
    on-disk baseline; the topology compare sees matching uids and takes the
    no-change exit, so the uids are never persisted."

    Through the real CLI: a clustered ``update``, its uids stripped (the
    graph stays one line), a trailing comment so the run gets past the
    inputs-unchanged gate without changing the topology, then ``update``."""
    src = tmp_path / "src"
    src.mkdir()
    app = src / "app.py"
    app.write_text("def alpha():\n    return 1\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    graph = src / "graphify-out" / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert all(n.get("uid") for n in data["nodes"]), data["nodes"]
    for node in data["nodes"]:
        node.pop("uid")
    graph.write_text(json.dumps(data), encoding="utf-8")
    assert (src / "graphify-out" / "GRAPH_REPORT.md").exists()
    app.write_text("def alpha():\n    return 1\n# trailing\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    after = json.loads(graph.read_text(encoding="utf-8"))["nodes"]
    missing = [n["id"] for n in after if not n.get("uid")]
    assert not missing, (missing, r.stdout)


def test_cx9_3_adding_a_project_keeps_the_uid_of_an_untouched_projects_framework(tmp_path):
    """[P2] build.py:1365-1366: "the non-code branch of uid keying ignores
    `pre_salt_id`; adding `Other.csproj` with the same `net8.0` target
    changes `App.csproj`'s framework id from `framework_net8_0` to
    `app_csproj_framework_net8_0` and gives it a new uid."

    The real extractor and build, before and after Other.csproj appears."""
    from graphify.extract import extract

    project = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>' \
              '</PropertyGroup></Project>\n'
    app = tmp_path / "App.csproj"
    app.write_text(project, encoding="utf-8")
    other = tmp_path / "Other.csproj"
    other.write_text(project, encoding="utf-8")

    def framework_uids(paths):
        G = build([extract(paths, root=tmp_path)], root=str(tmp_path))
        return {nid: d.get("uid") for nid, d in G.nodes(data=True)
                if d.get("label") == "net8.0" and Path(str(d.get("source_file"))).name == "App.csproj"}

    alone = framework_uids([app])
    together = framework_uids([app, other])
    assert len(alone) == 1 == len(together), (alone, together)
    assert list(alone.values()) == list(together.values()), (alone, together)


def test_cx9_4_an_absolute_saved_short_id_is_noted_when_the_root_is_known(tmp_path):
    """[P3] build.py:2272-2273: "`legacy_id_note()` computes the prefix
    with the known scan root but does not pass the root to
    `graph_has_legacy_ids()`, so absolute saved source_file paths are
    skipped: a saved `app` node for `<root>/pkg/app.py` is upgraded without
    the legacy-id note."

    The control: the same node with a root-relative path is noted."""
    graph = tmp_path / "graphify-out" / "graph.json"

    def node(source):
        return {"id": "app", "label": "app.py", "file_type": "code", "source_file": source,
                "source_location": "L1"}

    assert legacy_id_note([node("pkg/app.py")], graph, root=tmp_path) is not None
    assert legacy_id_note([node((tmp_path / "pkg" / "app.py").as_posix())], graph, root=tmp_path) is not None


def test_cx9_1_a_markdown_typed_page_and_twin_still_fold(tmp_path):
    """Both records folded: a ``markdown`` page and a ``markdown`` twin are
    the page, as build_from_json folds them."""
    from graphify.build import assign_uids

    page = _doc("guide", "guide.md", "guide.md", node_kind="page", _origin="ast", file_type="markdown")
    twin = _doc("guide_doc", "guide.md", "Guide", file_type="markdown")
    assign_uids([page, twin], [], str(tmp_path))
    assert page["uid"] == twin["uid"]


def test_cx9_2_a_second_unchanged_update_takes_the_no_change_exit(tmp_path):
    """Once the uids are on disk, a run that changes no topology leaves the
    graph alone: only a graph that needed them is rewritten."""
    src = tmp_path / "src"
    src.mkdir()
    app = src / "app.py"
    app.write_text("def alpha():\n    return 1\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    graph = src / "graphify-out" / "graph.json"
    before = graph.read_bytes()
    app.write_text("def alpha():\n    return 1\n# trailing\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    assert "No code-graph topology changes detected" in r.stdout, r.stdout
    assert graph.read_bytes() == before


def test_cx9_2_upgrade_saved_graph_says_whether_it_upgraded(tmp_path):
    from graphify.build import upgrade_saved_graph

    assert upgrade_saved_graph({"nodes": None}, str(tmp_path)) is False
    node = {"id": "x", "label": "x", "file_type": "concept", "source_file": "a.md"}
    data = {"nodes": [node], "links": []}
    assert upgrade_saved_graph(data, str(tmp_path)) is True
    assert node["uid"].startswith("1:")
    assert upgrade_saved_graph(data, str(tmp_path)) is False
    node["uid"] = "0:old"
    assert upgrade_saved_graph(data, str(tmp_path)) is True


def test_cx9_3_a_salted_concept_keys_on_its_pre_salt_id(tmp_path):
    from graphify.build import assign_uids

    plain = {"id": "framework_net8_0", "label": "net8.0", "file_type": "concept", "source_file": "App.csproj"}
    salted = {**plain, "id": "app_csproj_framework_net8_0", "pre_salt_id": "framework_net8_0"}
    assign_uids([plain], [], str(tmp_path))
    assign_uids([salted], [], str(tmp_path))
    assert salted["uid"] == plain["uid"]


def _absolute_node(tmp_path, rel, node_id):
    return {"id": node_id, "label": Path(rel).name, "file_type": "code",
            "source_file": (tmp_path / rel).as_posix(), "source_location": "L1"}


def test_cx9_4_a_current_id_graph_with_absolute_paths_gets_no_note(tmp_path):
    graph = tmp_path / "graphify-out" / "graph.json"
    assert legacy_id_note([_absolute_node(tmp_path, "pkg/app.py", "pkg_app")], graph, root=tmp_path) is None


def test_cx9_4_absolute_paths_under_a_relative_marker_are_read_under_its_base(tmp_path):
    """``update src`` from the parent: marker ``src``, paths under the
    parent. A path whose own first folder is ``src`` keeps it: the prefix
    is stripped from the base-relative path, not the root-relative one."""
    root = tmp_path / "src"
    out = root / "graphify-out"
    out.mkdir(parents=True)
    (out / ".graphify_root").write_text("src", encoding="utf-8")
    graph = out / "graph.json"
    assert legacy_id_note([_absolute_node(root, "pkg/app.py", "pkg_app")], graph, root=root) is None
    assert legacy_id_note([_absolute_node(root, "src/pkg/app.py", "src_pkg_app")], graph, root=root) is None
    assert legacy_id_note([_absolute_node(root, "pkg/app.py", "app")], graph, root=root) is not None
    assert legacy_id_note([_absolute_node(root, "src/pkg/app.py", "pkg_app")], graph, root=root) is not None


def _reconcile(tmp_path, saved):
    from graphify.watch import _reconcile_existing_graph

    out = tmp_path / "graphify-out"
    out.mkdir(exist_ok=True)
    graph = out / "graph.json"
    if saved is not None:
        graph.write_text(json.dumps(saved), encoding="utf-8")
    return _reconcile_existing_graph(
        graph, {"nodes": [], "edges": [], "hyperedges": []}, out=out, project_root=tmp_path,
        watch_root=tmp_path, code_files=[], extract_targets=[], full_rebuild=True,
        deleted_paths=set(), deleted_source_identities=set())


def test_cx9_2_reconcile_reports_no_upgrade_without_a_saved_graph(tmp_path, monkeypatch):
    assert _reconcile(tmp_path, None)[2] is False
    import graphify.build

    monkeypatch.setattr(graphify.build, "_read_existing_graph_json", lambda path: None)
    assert _reconcile(tmp_path, {"nodes": [], "links": []})[2] is False


def test_cx9_2_a_failed_reconcile_still_reports_the_upgrade(tmp_path, monkeypatch):
    import graphify.watch

    def fail(*args, **kwargs):
        raise OSError("boom")

    monkeypatch.setattr(graphify.watch, "_StoredSourcePaths", fail)
    saved = {"nodes": [{"id": "x", "label": "x", "file_type": "concept", "source_file": "a.md"}], "links": []}
    result, baseline, upgraded = _reconcile(tmp_path, saved)
    assert upgraded is True
    assert result["nodes"] == []
    assert baseline["nodes"][0]["uid"].startswith("1:")
