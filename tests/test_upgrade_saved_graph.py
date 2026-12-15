"""A saved graph.json gets this scheme's uids on load (#3774); one that holds
pre-#1504 short ids too, with a rebuild note (decisions D-o, D-s)."""
from __future__ import annotations

import copy
import json
import re

import pytest

from graphify.build import assign_uids, build, legacy_id_note, saved_paths_base, upgrade_saved_graph
from graphify.export import to_json


def _project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("def run():\n    pass\n", encoding="utf-8")
    (root / "README.md").write_text("# Notes\n## Setup\n### Config\n", encoding="utf-8")
    return root


def _extraction():
    nodes = [
        {"id": "src_a_run", "label": "run()", "file_type": "code", "source_file": "src/a.py",
         "source_location": "L1", "_origin": "ast"},
        {"id": "src_a_why", "label": "Runs once.", "file_type": "rationale", "source_file": "src/a.py",
         "source_location": "L2"},
        {"id": "src_a_why_more", "label": "Twice is a bug.", "file_type": "rationale",
         "source_file": "src/a.py", "source_location": "L3"},
        {"id": "readme", "label": "README.md", "file_type": "document", "source_file": "README.md",
         "source_location": "L1", "node_kind": "page", "_origin": "ast"},
        {"id": "readme_setup", "label": "Setup", "file_type": "document", "source_file": "README.md",
         "source_location": "L2", "node_kind": "heading", "_origin": "ast"},
        {"id": "readme_setup_config", "label": "Config", "file_type": "document", "source_file": "README.md",
         "source_location": "L3", "node_kind": "heading", "_origin": "ast"},
        {"id": "readme_retry", "label": "Retry policy", "file_type": "concept", "source_file": "README.md",
         "_origin": "semantic"},
    ]
    edges = [
        {"source": "readme", "target": "readme_setup", "relation": "contains", "source_file": "README.md"},
        {"source": "readme_setup", "target": "readme_setup_config", "relation": "contains",
         "source_file": "README.md"},
        {"source": "src_a_why", "target": "src_a_run", "relation": "rationale_for", "source_file": "src/a.py"},
        {"source": "src_a_why_more", "target": "src_a_why", "relation": "rationale_for",
         "source_file": "src/a.py"},
    ]
    return {"nodes": nodes, "edges": edges, "hyperedges": []}


def _saved(tmp_path):
    """graph.json of a fresh build of the project, and its ``{id: uid}``."""
    root = _project(tmp_path)
    graph_path = root / "graphify-out" / "graph.json"
    graph_path.parent.mkdir()
    G = build([_extraction()], root=str(root))
    assert to_json(G, {}, str(graph_path), force=True) is True
    data = json.loads(graph_path.read_text(encoding="utf-8"))
    return graph_path, data, {n["id"]: n["uid"] for n in data["nodes"]}


@pytest.mark.parametrize("links_key", ["links", "edges"])
def test_a_graph_without_uids_gets_the_uids_of_a_fresh_build(tmp_path, links_key):
    graph_path, data, fresh = _saved(tmp_path)
    assert len(fresh) == 7 and all(uid.startswith("1:") for uid in fresh.values())
    for node in data["nodes"]:
        del node["uid"]
    if links_key == "edges":
        data["edges"] = data.pop("links")
    before = copy.deepcopy(data)
    upgrade_saved_graph(data, str(graph_path.parents[1]))
    assert {n["id"]: n["uid"] for n in data["nodes"]} == fresh
    for node in data["nodes"]:
        del node["uid"]
    assert data == before, "the upgrade changed more than the uids"


def test_a_uid_of_another_scheme_is_replaced_and_a_current_one_is_kept(tmp_path):
    graph_path, data, fresh = _saved(tmp_path)
    by_id = {n["id"]: n for n in data["nodes"]}
    by_id["src_a_run"]["uid"] = "0:0123456789abcdef"
    by_id["readme_retry"]["uid"] = "1:kept"
    upgrade_saved_graph(data, str(graph_path.parents[1]))
    assert by_id["src_a_run"]["uid"] == fresh["src_a_run"]
    assert by_id["readme_retry"]["uid"] == "1:kept"


def test_a_graph_whose_nodes_all_carry_a_current_uid_is_left_as_it_is(tmp_path):
    graph_path, data, _ = _saved(tmp_path)
    before = copy.deepcopy(data)
    upgrade_saved_graph(data, str(graph_path.parents[1]))
    assert data == before


def test_a_graph_with_no_node_list_is_left_as_it_is(tmp_path):
    data = {"nodes": None, "links": []}
    upgrade_saved_graph(data, str(tmp_path))
    assert data == {"nodes": None, "links": []}


def test_a_legacy_short_id_graph_is_upgraded_and_noted(tmp_path):
    """``pkg/app.py`` keyed ``app`` (pre-#1504): two ``app.py`` files shared
    one id, so the graph may hold merged nodes no upgrade can split. It is
    upgraded like any other, and the note offers both rebuilds."""
    data = {"nodes": [{"id": "app", "label": "app.py", "file_type": "code", "source_file": "pkg/app.py",
                       "source_location": "L1"}], "links": []}
    graph_path = tmp_path / "graphify-out" / "graph.json"
    note = legacy_id_note(data["nodes"], graph_path)
    assert note is not None
    assert re.search(r"extract <path> --force` .*calls the LLM.*--force --code-only` \(no LLM", note), note
    upgrade_saved_graph(data, str(tmp_path))
    assert data["nodes"][0]["uid"].startswith("1:")


def test_a_graph_with_current_ids_gets_no_note(tmp_path):
    nodes = [{"id": "pkg_app", "label": "app.py", "file_type": "code", "source_file": "pkg/app.py",
              "source_location": "L1"}]
    assert legacy_id_note(nodes, tmp_path / "graphify-out" / "graph.json") is None


def test_the_note_reads_the_relative_marker_offset(tmp_path):
    """``update sub`` from the parent stores ``sub/pkg/app.py`` for the id
    ``pkg_app``, and the marker ``sub`` records that offset."""
    graph_path = tmp_path / "graphify-out" / "graph.json"
    graph_path.parent.mkdir()
    (graph_path.parent / ".graphify_root").write_text("sub", encoding="utf-8")
    nodes = [{"id": "pkg_app", "label": "app.py", "file_type": "code", "source_file": "sub/pkg/app.py",
              "source_location": "L1"}]
    assert legacy_id_note(nodes, graph_path) is None


def _uid_legacy_stem_nodes():
    """Two nodes of a uid-aware build whose file node ``app`` of ``pkg/app.py``
    reads as a pre-#1504 short stem to :func:`graph_has_legacy_ids`."""
    return [
        {"id": "app", "label": "app.py", "file_type": "code", "source_file": "pkg/app.py",
         "source_location": "L1", "uid": "1:0123456789abcdef"},
        {"id": "app_alpha", "label": "alpha()", "file_type": "code", "source_file": "pkg/app.py",
         "source_location": "L4", "uid": "1:fedcba9876543210"},
    ]


def test_a_legacy_stem_graph_whose_nodes_all_carry_a_uid_is_left_as_it_is(tmp_path):
    """A uid on every node: the upgrade changes nothing, even where the
    heuristic reads an id as a short stem (that is only noted, D-s)."""
    data = {"nodes": _uid_legacy_stem_nodes(), "links": []}
    before = copy.deepcopy(data)
    upgrade_saved_graph(data, str(tmp_path))
    assert data == before


def test_a_legacy_stem_graph_with_one_node_without_a_uid_upgrades_that_node(tmp_path):
    nodes = _uid_legacy_stem_nodes()
    del nodes[1]["uid"]
    data = {"nodes": nodes, "links": []}
    upgrade_saved_graph(data, str(tmp_path))
    assert data["nodes"][0]["uid"] == "1:0123456789abcdef"
    assert data["nodes"][1]["uid"].startswith("1:")


def test_a_subfolder_graph_with_an_absolute_marker_is_not_read_as_legacy(tmp_path):
    """cx4_4's layout: ``update src`` with an absolute GRAPHIFY_OUT stores
    ``src/app.py`` relative to the invocation directory and writes an
    absolute marker. Ids are minted from the scan root ``src``, so the file
    node ``app`` is current, not the old one-parent stem of ``src/app.py``:
    the run that knows its root and path base reads no legacy id, and
    upgrades the node from them (D-t). The marker alone reads it as legacy;
    a root outside the path base, or the path base itself, has no offset."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    graph_path = tmp_path / "shared-out" / "graph.json"
    graph_path.parent.mkdir()
    (graph_path.parent / ".graphify_root").write_text(str(src), encoding="utf-8")
    data = {"nodes": [{"id": "app", "label": "app.py", "file_type": "code", "source_file": "src/app.py",
                       "source_location": "L1", "_origin": "ast"}], "links": []}
    assert legacy_id_note(data["nodes"], graph_path, root=src, relative_to=tmp_path) is None
    assert legacy_id_note(data["nodes"], graph_path) is not None
    assert legacy_id_note(data["nodes"], graph_path, root=src, relative_to=tmp_path / "elsewhere") is not None
    assert legacy_id_note(data["nodes"], graph_path, root=tmp_path) is not None
    upgrade_saved_graph(data, str(src), relative_to=str(tmp_path))
    fresh = [{**{k: v for k, v in data["nodes"][0].items() if k != "uid"}, "source_file": "app.py"}]
    assign_uids(fresh, [], str(src))
    assert data["nodes"][0]["uid"] == fresh[0]["uid"]


def _graph_with_marker(tmp_path, marker):
    """A graph.json path under ``proj/src/graphify-out`` with ``marker`` as
    its ``.graphify_root`` (none when ``marker`` is None)."""
    out = tmp_path / "proj" / "src" / "graphify-out"
    out.mkdir(parents=True)
    if marker is not None:
        (out / ".graphify_root").write_text(marker, encoding="utf-8")
    return out / "graph.json"


@pytest.mark.parametrize(("marker", "levels"), [("src", 1), ("proj/src", 2), ("./src/", 1)])
def test_saved_paths_are_under_the_dir_the_relative_marker_offsets_the_root_from(tmp_path, marker, levels):
    """``update src`` from ``proj`` wrote ``src``: the saved paths are under
    ``proj``, whatever base this run gives its own records (D-u)."""
    graph_path = _graph_with_marker(tmp_path, marker)
    root = (tmp_path / "proj" / "src").resolve()
    assert saved_paths_base(graph_path, str(root), str(tmp_path / "run-base")) == str(root.parents[levels - 1])


@pytest.mark.parametrize("marker", [None, "", ".", "ABSOLUTE", "../src", "lib"])
def test_saved_paths_without_a_usable_offset_are_under_the_runs_base(tmp_path, marker):
    """No marker, an absolute one, ``.``, one leaving the cwd, or one that
    is not the end of the scan root: the run's own base (D-t)."""
    marker = str(tmp_path / "proj" / "src") if marker == "ABSOLUTE" else marker
    graph_path = _graph_with_marker(tmp_path, marker)
    root = str(tmp_path / "proj" / "src")
    assert saved_paths_base(graph_path, root, "run-base") == "run-base"
    assert saved_paths_base(graph_path, root) is None


def test_saved_paths_of_a_run_without_a_scan_root_are_under_the_runs_base(tmp_path):
    graph_path = _graph_with_marker(tmp_path, "src")
    assert saved_paths_base(graph_path, None, "run-base") == "run-base"


def test_the_note_reads_a_relative_marker_before_the_runs_base(tmp_path):
    """``extract src`` from ``proj`` on a graph ``update src`` wrote: the
    saved ``src/app.py`` is ``app.py`` of the scan root, so ``app`` is no
    pre-#1504 stem (D-u)."""
    graph_path = _graph_with_marker(tmp_path, "src")
    nodes = [{"id": "app", "label": "app.py", "file_type": "code", "source_file": "src/app.py",
              "source_location": "L1"}]
    assert legacy_id_note(nodes, graph_path, root=tmp_path / "proj" / "src") is None
