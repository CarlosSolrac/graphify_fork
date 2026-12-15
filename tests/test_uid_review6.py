"""Codex round 6 on the stable node uid change (#3774): reproductions.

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
from tests.test_node_uids import _explains, _heading, _rationale
from tests.test_uid_review4 import _RICH, _build, _doc, _guides


@pytest.mark.xfail(
    strict=True,
    reason="known gap, accepted (decision D-r): an old-style alias respelled in case on re-extraction is "
    "unmatched if dedup merges it in that run",
)
def test_cx6_1_a_respelled_legacy_alias_merged_by_dedup_is_guarded(tmp_path):
    """[P2] build.py:3388-3393: "raw graph saves `guide_topic` and
    `api_guide_topic` with the same uid; re-extracting `guide_topic` as
    `GUIDE_topic` still identifies the same alias; if dedup merges it into
    the other record, the raw-id intersection is empty and the guard allows
    the 2-to-1 overwrite." """
    _guides(tmp_path, "api")
    saved = [_doc("guide_topic", "api/guide.md", "Topic"), _doc("api_guide_topic", "api/guide.md", "Topic")]
    assign_uids(saved, [], str(tmp_path))
    assert saved[0]["uid"] == saved[1]["uid"]
    _, new, removed = _build(tmp_path, [_doc("GUIDE_topic", "api/guide.md", "Topic"),
                                        _doc("api_guide_topic", "api/guide.md", "Topic", **_RICH)])
    assert [nid for _, nid in removed] == ["GUIDE_topic"]
    assert dedup_lost_saved_ids(saved, new, removed) == ["guide_topic"]


def test_cx6_2_update_of_a_shared_out_subfolder_graph_with_a_nested_same_named_file_is_not_refused(tmp_path):
    """[P2] build.py:1696-1702: "absolute GRAPHIFY_OUT, `update src` stores
    `src/a.py` for file id `a`; if the scan also contains `src/src/a.py`,
    the existence check finds that file and assumes scan-root-relative
    paths; the valid id `a` is misclassified legacy and refused."

    Driven through the real CLI, as cx5_5: the first update writes the
    graph, its uids are stripped so the legacy check runs, and a second
    update reads it."""
    src = tmp_path / "src"
    (src / "src").mkdir(parents=True)
    (src / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (src / "src" / "a.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    out = tmp_path / "shared-out"
    env = {**os.environ, "GRAPHIFY_OUT": str(out)}

    def graphify(*args):
        return subprocess.run([sys.executable, "-m", "graphify", *args], cwd=tmp_path, env=env,
                              capture_output=True, text=True)

    first = graphify("update", "src", "--no-cluster")
    assert first.returncode == 0, first.stderr
    graph = out / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    files = {n["id"]: n["source_file"] for n in data["nodes"] if n.get("source_location") == "L1"}
    assert files.get("a") == "src/a.py", files
    assert files.get("src_a") == "src/src/a.py", files
    for node in data["nodes"]:
        node.pop("uid")  # a graph saved before uids: the legacy check runs
    graph.write_text(json.dumps(data), encoding="utf-8")
    # a change to scan: an unchanged tree exits before the saved graph is read
    (src / "a.py").write_text("def alpha():\n    return 3\n", encoding="utf-8")
    second = graphify("update", "src", "--no-cluster")
    # no graph is refused (D-s), and the update reads the note with its own
    # offset ``src``, so ``a`` of src/a.py is no short stem (D-t)
    assert second.returncode == 0, second.stderr
    assert "short node ids" not in second.stderr, second.stderr
    assert all(n["uid"].startswith("1:") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"])


def test_cx6_3_same_label_rationales_explaining_the_second_one_do_not_abort(tmp_path):
    """[P2] build.py:1398-1405: "two same-label rationales in one file point
    to the second rationale (including its self-loop); ranking re-enters for
    the same group, the inner call removes the group before the key is
    ranked, `ranks[key]` raises KeyError and aborts the build." """
    nodes = [_rationale("a_why_1", "Why", 1), _rationale("a_why_2", "Why", 2)]
    edges = [_explains("a_why_1", "a_why_2"), _explains("a_why_2", "a_why_2")]
    assign_uids([dict(n) for n in nodes], [dict(e) for e in edges], None)


def test_cx6_4a_a_rationale_follows_its_new_twin_headings_final_uid():
    """[P2] build.py:1338-1344: "a new `Notes` heading inserted before a
    saved `Notes` heading gets a different uid, but a same-text rationale
    attached to it can receive the saved heading's rationale uid because
    `identity()` uses the provisional rank." """
    def why(nid, line):
        return _rationale(nid, "Why", line, source="README.md")

    saved = [_heading("readme_notes", "Notes", 5), why("why_b", 6)]
    assign_uids(saved, [_explains("why_b", "readme_notes")], None)
    # a new Notes heading above the saved one, explained by a same-text rationale;
    # the saved heading (now line-suffixed) keeps its uid
    after = [_heading("readme_notes", "Notes", 1), why("why_a", 2),
             {**_heading("readme_notes_5", "Notes", 5), "uid": saved[0]["uid"]}]
    assign_uids(after, [_explains("why_a", "readme_notes")], None)
    assert after[0]["uid"] != saved[0]["uid"]
    assert after[1]["uid"] != saved[1]["uid"], "the new heading's rationale took the saved heading's rationale uid"


def test_cx6_4b_a_rationale_of_a_doc_twin_keeps_its_uid_through_a_saved_graph_upgrade(tmp_path):
    """[P2] build.py:1338-1344: "a rationale attached to a `_doc` twin gets
    different uids in a fresh build vs a saved-graph upgrade." """
    (tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")
    page = _doc("guide", "guide.md", "guide.md", node_kind="page", _origin="ast")
    twin = _doc("guide_doc", "guide.md", "Guide")
    why = _rationale("guide_why", "Why", 3, source="guide.md")
    G = build([{"nodes": [page, twin, why], "edges": [_explains("guide_why", "guide_doc")], "hyperedges": []}],
              root=str(tmp_path))
    fresh = {nid: d["uid"] for nid, d in G.nodes(data=True)}
    assert set(fresh) == {"guide_doc", "guide_why"}
    data = {"nodes": [{"id": nid, **{k: v for k, v in d.items() if k != "uid"}} for nid, d in G.nodes(data=True)],
            "links": [{"source": u, "target": v, **d} for u, v, d in G.edges(data=True)]}
    upgrade_saved_graph(data, str(tmp_path))
    upgraded = {n["id"]: n["uid"] for n in data["nodes"]}
    assert upgraded["guide_doc"] == fresh["guide_doc"]
    assert upgraded["guide_why"] == fresh["guide_why"]


def test_cx6_5_a_dot_marker_graph_with_an_absolute_source_gets_no_cwd_dependent_uid(tmp_path, monkeypatch):
    """[P2] build.py:1719-1724: "pre-uid graph with a `.` marker and an
    absolute source_file; importing it from another directory with `global
    add` or `merge-graphs` uses the caller's cwd as scan root, so the node's
    uid depends on where the command runs."

    Decision D-r: both commands keep the uids nodes carry and give none, so
    from any cwd the node has no uid. The node is a symbol (not ``L1``), so
    the legacy-id check, which reads only file nodes, does not stand in the
    way."""
    import graphify.global_graph as gg

    project = tmp_path / "proj"
    (project / "graphify-out").mkdir(parents=True)
    (project / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (project / "graphify-out" / ".graphify_root").write_text(".", encoding="utf-8")
    graph = project / "graphify-out" / "graph.json"
    node = {"id": "app_alpha", "label": "alpha()", "file_type": "code", "source_file": str(project / "app.py"),
            "source_location": "L2", "_origin": "ast"}
    graph.write_text(json.dumps({"directed": False, "multigraph": False, "graph": {}, "nodes": [node],
                                 "links": []}), encoding="utf-8")
    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    uids = []
    for cwd in (project, tmp_path):
        monkeypatch.chdir(cwd)
        (gdir / "global-manifest.json").unlink(missing_ok=True)  # so the add is not skipped as unchanged
        gg.global_add(graph, "proj")
        uids += [n.get("uid") for n in json.loads((gdir / "global-graph.json").read_text(encoding="utf-8"))["nodes"]]
        out = tmp_path / "merged.json"
        r = subprocess.run([sys.executable, "-m", "graphify", "merge-graphs", str(graph), str(graph), "--out", str(out)],
                           cwd=cwd, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        uids += [n.get("uid") for n in json.loads(out.read_text(encoding="utf-8"))["nodes"]]
    assert uids and set(uids) == {None}


def test_cx6_6_the_merge_driver_keeps_the_current_sides_uid(tmp_path):
    """[P2] cli.py:3949-3951: "merge driver: current side has a valid uid;
    incoming pre-uid side has the same node with an absolute source path,
    hashed without a scan root; compose prefers incoming attributes so the
    guessed uid overwrites the valid one." """
    project = tmp_path / "proj"
    project.mkdir()
    (project / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    node = {"id": "app_alpha", "label": "alpha()", "file_type": "code", "source_file": "app.py",
            "source_location": "L1", "_origin": "ast"}
    current = [dict(node)]
    assign_uids(current, [], str(project))
    valid = current[0]["uid"]
    incoming = {**node, "source_file": str(project / "app.py")}

    def graph(nodes):
        return json.dumps({"directed": False, "multigraph": False, "graph": {}, "nodes": nodes, "links": []})

    base, cur, oth = (tmp_path / n for n in ("base.json", "cur.json", "oth.json"))
    base.write_text(graph([]), encoding="utf-8")
    cur.write_text(graph(current), encoding="utf-8")
    oth.write_text(graph([incoming]), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "graphify", "merge-driver", str(base), str(cur), str(oth)],
                       cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    merged = {n["id"]: n.get("uid") for n in json.loads(cur.read_text(encoding="utf-8"))["nodes"]}
    assert merged == {"app_alpha": valid}


def test_cx6_7_re_adding_a_project_keeps_the_uid_a_pre_uid_global_save_gave(tmp_path, monkeypatch):
    """[P2] global_graph.py:87-90: "saving an existing pre-uid global graph,
    `_save_global_graph` hashes namespaced ids like `myrepo::foo_bar`;
    `global_add` hashes `foo_bar` before prefixing, so re-adding a project
    changes an unchanged node's uid."

    Decision D-r: the global graph gives no uid, so the node has none
    before and after the re-add."""
    import graphify.global_graph as gg
    from tests.test_uid_writers import _legacy_graph

    gdir = tmp_path / ".graphify"
    monkeypatch.setattr(gg, "_GLOBAL_DIR", gdir)
    monkeypatch.setattr(gg, "_GLOBAL_GRAPH", gdir / "global-graph.json")
    monkeypatch.setattr(gg, "_GLOBAL_MANIFEST", gdir / "global-manifest.json")
    _legacy_graph(gdir / "global-graph.json", ["myrepo::foo_bar"])
    other = tmp_path / "other" / "graphify-out" / "graph.json"
    _legacy_graph(other, ["baz"])
    gg.global_add(other, "other")  # saves the global graph: myrepo::foo_bar gets no uid

    def uid_of(nid):
        data = json.loads((gdir / "global-graph.json").read_text(encoding="utf-8"))
        return next(n.get("uid") for n in data["nodes"] if n["id"] == nid)

    before = uid_of("myrepo::foo_bar")
    assert before is None
    mine = tmp_path / "myrepo" / "graphify-out" / "graph.json"
    _legacy_graph(mine, ["foo_bar"])
    gg.global_add(mine, "myrepo")
    assert uid_of("myrepo::foo_bar") == before


def test_cx6_8_a_heading_label_cannot_spell_a_twins_ordinal():
    """[P3] build.py:1445-1449: "two headings labelled `A` and a third
    labelled `A\\x1f\\x1e2`: the third hashes to the same uid as the second
    `A`." """
    nodes = [_heading("readme_a", "A", 1), _heading("readme_a_3", "A", 3), _heading("readme_a_2", "A\x1f\x1e2", 5)]
    assign_uids(nodes, [], None)
    assert len({n["uid"] for n in nodes}) == 3, [n["uid"] for n in nodes]
