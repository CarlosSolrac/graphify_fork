"""Codex round 11 on the stable node uid change (#3774): reproductions.

Each test asserts the outcome the finding expects, so it fails while the
finding stands.
"""
from __future__ import annotations

import json

import pytest

from graphify.build import build, upgrade_saved_graph
from graphify.dedup import _pick_winner  # pyright: ignore[reportPrivateUsage]
from tests.test_dedup_shrink_refuses_force_write import _error_line
from tests.test_node_uids import _code, _explains, _rationale
from tests.test_uid_review10 import _RICH, _concept, _extract_in_process

_PROJECT = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>' \
           '</PropertyGroup></Project>\n'


def test_cx11_1_a_salted_framework_does_not_outrank_an_equally_rich_concept_by_its_pre_salt_id(tmp_path):
    """[P2] resolution.py:1321: "the new `pre_salt_id` field counts toward
    dedup's content-richness score, so it changes which node dedup keeps:
    two `.csproj` files targeting `net8.0` plus a README concept of the
    same label and otherwise equally rich; before, the survivor was
    `readme_tfm`, now a project-specific framework id."

    The real csproj extractor and build. Before pre_salt_id the records
    tie on richness and the shorter id survives."""
    from graphify.extract import extract

    for name in ("App.csproj", "Other.csproj"):
        (tmp_path / name).write_text(_PROJECT, encoding="utf-8")
    (tmp_path / "README.md").write_text("net8.0\n", encoding="utf-8")
    projects = extract([tmp_path / "App.csproj", tmp_path / "Other.csproj"], root=tmp_path)
    assert any(n.get("pre_salt_id") == "framework_net8_0" for n in projects["nodes"]), projects["nodes"]
    readme = {"id": "readme_tfm", "label": "net8.0", "file_type": "concept", "source_file": "README.md",
              "source_location": None, "_origin": "ast"}
    G = build([projects, {"nodes": [readme], "edges": [], "hyperedges": []}], root=str(tmp_path))
    assert sorted(nid for nid, d in G.nodes(data=True) if d.get("label") == "net8.0") == ["readme_tfm"]


@pytest.mark.parametrize("bookkeeping", [{"pre_salt_id": "framework_net8_0"}, {"uid": "1:0123456789abcdef"},
                                         {"pre_salt_id": "framework_net8_0", "uid": "1:0123456789abcdef"}])
def test_cx11_1_identity_bookkeeping_does_not_pick_the_survivor(bookkeeping):
    """The survivor is the same with and without ``pre_salt_id`` and ``uid``
    on either candidate."""
    salted = {"id": "app_csproj_framework_net8_0", "label": "net8.0", "file_type": "concept",
              "source_file": "App.csproj", "source_location": "L1", "_origin": "ast"}
    plain = {**salted, "id": "readme_tfm", "source_file": "README.md"}
    assert _pick_winner([salted, plain])["id"] == "readme_tfm"
    assert _pick_winner([{**salted, **bookkeeping}, plain])["id"] == "readme_tfm"
    assert _pick_winner([salted, {**plain, **bookkeeping}])["id"] == "readme_tfm"


def test_cx11_2_extract_guards_a_graph_a_recipe_built_with_build_and_no_root(monkeypatch, tmp_path, capsys):
    """[P2] build.py:3268-3270: "`build()` still assigns uids with
    root=None; an absolute source_file then gets a uid keyed on the
    absolute path that later extract/upgrade never fixes, so the guard
    misses a removal."

    As cx10_4, with ``build(extractions)`` (no root) in place of
    ``build_from_json``: the next ``extract`` emits a richer twin of the
    saved concept, and dedup merges the saved one away."""
    from graphify.export import to_json

    corpus = tmp_path / "repo"
    corpus.mkdir()
    (corpus / "README.md").write_text("# Notes\nRetries.\n", encoding="utf-8")
    readme = (corpus / "README.md").as_posix()
    out = corpus / "graphify-out"
    out.mkdir()
    (out / ".graphify_root").write_text(str(corpus.resolve()), encoding="utf-8")
    graph = out / "graph.json"
    G = build([{"nodes": [_concept("readme_retry_b", "Retry policy", readme, 2)], "edges": [], "hyperedges": []}])
    assert to_json(G, {0: list(G.nodes)}, str(graph), force=True) is not False
    saved = json.loads(graph.read_text(encoding="utf-8"))["nodes"]
    assert [n["id"] for n in saved] == ["readme_retry_b"] and "uid" not in saved[0], saved
    before = graph.read_bytes()

    fresh = [_concept("readme_retry_a", "Retry policy", readme, 1, **_RICH),
             _concept("readme_retry_b", "Retry policy", readme, 2)]
    code = _extract_in_process(monkeypatch, tmp_path, "repo", fresh)
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "readme_retry_b" in _error_line(err)
    assert graph.read_bytes() == before


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-w): a rationale_for edge naming an AST "
                   "symbol by its old-stem alias keys the fresh uid on the alias, the upgrade on the resolved symbol")
def test_cx11_3_an_upgraded_rationale_of_an_aliased_symbol_has_its_fresh_uid(tmp_path):
    """[P2] build.py:1472-1474: "a rationale edge naming an AST symbol by a
    short alias: uid assignment hashes the unresolved id, graph assembly
    resolves the edge to the canonical endpoint, so upgrading a pre-uid
    copy hashes the canonical target and the uids differ."

    One extraction, built twice: the saved graph is its build with the uids
    stripped (a graph written before uids), then upgraded."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    nodes = [_code("pkg_a_run", source="pkg/a.py"),
             _rationale("pkg_a_rationale_3", "Why: run is idempotent.", 3, source="pkg/a.py")]
    edges = [{**_explains("pkg_a_rationale_3", "a_run"), "source_file": "pkg/a.py"}]

    G = build([{"nodes": [dict(n) for n in nodes], "edges": [dict(e) for e in edges], "hyperedges": []}],
              root=str(tmp_path), directed=True)
    assert G.has_edge("pkg_a_rationale_3", "pkg_a_run"), list(G.edges)
    fresh_uid = G.nodes["pkg_a_rationale_3"]["uid"]
    data = {"nodes": [{**{k: v for k, v in d.items() if k != "uid"}, "id": nid} for nid, d in G.nodes(data=True)],
            "links": [{**d, "source": u, "target": v} for u, v, d in G.edges(data=True)]}
    upgrade_saved_graph(data, str(tmp_path))
    upgraded = {n["id"]: n["uid"] for n in data["nodes"]}
    assert upgraded["pkg_a_rationale_3"] == fresh_uid, (upgraded, fresh_uid)
