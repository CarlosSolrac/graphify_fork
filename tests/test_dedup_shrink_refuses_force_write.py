"""A complete `graphify extract` must not force-write a shrink that dedup caused (#3774).

A full build sets force=True, and to_json then skips the #479 node-count check.
Dedup can merge a same-file duplicate and replace graph.json with no message.
A deleted file is a different shrink: that write still happens.
`--allow-dedup-shrink` is the only flag that accepts the dedup shrink.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import graphify.__main__ as mainmod


def _notes(corpus):
    readme = str(corpus / "README.md")
    return [
        {
            "id": "readme_decisions_a",
            "label": "Decisions",
            "file_type": "document",
            "source_file": readme,
            "source_location": "L1",
            "_origin": "semantic",
        },
        {
            "id": "readme_decisions_b",
            "label": "Decisions",
            "file_type": "document",
            "source_file": readme,
            "source_location": "L2",
            "_origin": "semantic",
        },
        {
            "id": "readme_overview",
            "label": "Overview",
            "file_type": "document",
            "source_file": readme,
            "source_location": "L3",
            "_origin": "semantic",
        },
    ]


_RICH = {"description": "d", "summary": "s", "tags": ["t"]}


def _uid_of(record):
    """The uid a build gives ``record`` (scan root: the record's corpus)."""
    from graphify.build import assign_uids

    copy = dict(record)
    assign_uids([copy], [], str(Path(record["source_file"]).parent))
    return copy["uid"]


def _write_graph(path, nodes, *, uids=False):
    """graph.json holding ``nodes``. ``uids``: as a build that gives stable
    node uids saved them, under the corpus root the graph sits in."""
    if uids:
        from graphify.build import assign_uids

        nodes = [dict(n) if isinstance(n, dict) else n for n in nodes]
        assign_uids(nodes, [], str(path.parents[2]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"nodes": nodes, "links": []}),
        encoding="utf-8",
    )


def _node_ids(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return [n["id"] for n in data["nodes"]]


def _corpus(tmp_path):
    (tmp_path / "README.md").write_text("# Notes\nThe entry point overview.\n", encoding="utf-8")
    (tmp_path / "GUIDE.md").write_text("# Guide\nHow to use the thing.\n", encoding="utf-8")
    return tmp_path


def _arm(monkeypatch, tmp_path, *, nodes, extra_argv=()):
    corpus = _corpus(tmp_path)
    out_dir = tmp_path / "out"
    graph_path = out_dir / "graphify-out" / "graph.json"
    _write_graph(graph_path, nodes)
    # the scan root marker every extract writes beside graph.json
    (graph_path.parent / ".graphify_root").write_text(str(corpus.resolve()), encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")

    def _stub_corpus(paths, **kwargs):
        on_chunk = kwargs.get("on_chunk_done")
        if on_chunk:
            on_chunk(0, 1, {"nodes": [], "edges": [], "hyperedges": []})
        return {
            "nodes": nodes,
            "edges": [],
            "hyperedges": [],
            "input_tokens": 10,
            "output_tokens": 5,
        }

    monkeypatch.setattr("graphify.llm.extract_corpus_parallel", _stub_corpus)
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(
        mainmod.sys, "argv",
        ["graphify", "extract", str(corpus), "--backend", "claude",
         "--out", str(out_dir), *extra_argv],
    )
    return graph_path


def _run():
    try:
        mainmod.main()
    except SystemExit as exc:
        return exc.code
    return 0


def test_complete_run_refuses_a_same_file_dedup_shrink(monkeypatch, tmp_path, capsys):
    """Two same-file duplicates plus one keeper. Dedup merges the pair.
    The file on disk must keep all three nodes. graph.json has no uids: it
    is upgraded on load and compared by uid, so the merged id is named."""
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path))
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert _node_ids(graph_path) == [
        "readme_decisions_a",
        "readme_decisions_b",
        "readme_overview",
    ]
    assert "dropped 1 saved node(s): readme_decisions_b." in _error_line(err)
    assert "--allow-dedup-shrink" in err


def test_allow_dedup_shrink_writes_the_smaller_graph(monkeypatch, tmp_path):
    graph_path = _arm(
        monkeypatch, tmp_path, nodes=_notes(tmp_path),
        extra_argv=["--allow-dedup-shrink"],
    )
    code = _run()
    ids = _node_ids(graph_path)
    assert code in (None, 0)
    assert len(ids) == 2
    assert "readme_overview" in ids
    assert not {"readme_decisions_a", "readme_decisions_b"} <= set(ids)
    raw = graph_path.read_text(encoding="utf-8")
    assert "_entity_dedup_removed" not in raw
    assert "_pruned_node_count" not in raw


def test_a_deleted_file_still_writes(monkeypatch, tmp_path):
    """The shrink is one missing file. Dedup merges nothing. The write proceeds."""
    corpus = tmp_path
    readme = str(corpus / "README.md")
    gone = str(corpus / "gone.md")
    nodes = [
        {
            "id": "readme_overview",
            "label": "Overview",
            "file_type": "document",
            "source_file": readme,
            "source_location": "L1",
            "_origin": "semantic",
        },
        {
            "id": "gone_notes",
            "label": "Gone notes",
            "file_type": "document",
            "source_file": gone,
            "source_location": "L1",
            "_origin": "semantic",
        },
    ]
    fresh = [nodes[0]]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    # Replace the seeded graph with both files. The stub still returns only README.
    _write_graph(graph_path, nodes)
    code = _run()
    ids = _node_ids(graph_path)
    assert code in (None, 0)
    assert "gone_notes" not in ids
    assert "readme_overview" in ids


def test_to_json_does_not_store_shrink_accounting(tmp_path):
    """build() records the counters on the graph object. to_json must not
    write them. Callers other than extract follow that path (#3774)."""
    from graphify.build import build
    from graphify.export import to_json

    G = build([{"nodes": _notes(tmp_path), "edges": [], "hyperedges": []}])
    assert G.graph.get("_dedup_collapsed") == 1
    out = tmp_path / "graph.json"
    assert to_json(G, {}, str(out), force=True) is True
    raw = out.read_text(encoding="utf-8")
    assert "_dedup_collapsed" not in raw
    assert "_pruned_node_count" not in raw


def test_pruned_node_count_ignores_a_stub_created_this_run(tmp_path):
    """A source-less stub minted this run and then orphaned by the prune is
    not a saved node. It must not excuse a dedup shrink."""
    from graphify.build import build_merge

    root = tmp_path / "repo"
    root.mkdir()
    kept = "README.md"
    gone = "gone.md"
    disk = [
        {"id": "kept", "label": "Overview", "file_type": "document", "source_file": kept},
        {"id": "gone", "label": "Gone", "file_type": "document", "source_file": gone},
    ]
    graph_path = root / "graphify-out" / "graph.json"
    _write_graph(graph_path, disk)
    stub_edge = {"source": "gone", "target": "fresh_stub", "source_file": gone}
    chunk = {
        "nodes": [
            {"id": "kept", "label": "Overview", "file_type": "document", "source_file": kept},
            {"id": "fresh_stub", "label": "Path", "file_type": "code"},
        ],
        "edges": [stub_edge],
        "hyperedges": [],
    }
    G = build_merge([chunk], graph_path, prune_sources=[gone], dedup=False, root=root)
    assert "gone" not in G
    assert "fresh_stub" not in G
    assert G.graph.get("_pruned_node_count") == 1


def _doc(corpus, nid, label, line, *, source="README.md", **extra):
    return {
        "id": nid,
        "label": label,
        "file_type": "document",
        "source_file": str(corpus / source),
        "source_location": f"L{line}",
        "_origin": "semantic",
        **extra,
    }


def _error_line(err):
    return next(line for line in err.splitlines() if line.startswith("[graphify extract] error:"))


def test_incremental_extract_writes_when_a_changed_file_lost_a_symbol(monkeypatch, tmp_path, capsys):
    """#5975: README.md no longer has its "Lost" section, and it emits one id
    twice. Dedup compresses the twin records; no saved id is merged away. The
    smaller graph is the right one and must be written."""
    saved = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        _doc(tmp_path, "readme_decisions", "Decisions", 2),
        _doc(tmp_path, "readme_lost", "Lost", 3),
    ]
    fresh = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        _doc(tmp_path, "readme_decisions", "Decisions", 2),
        _doc(tmp_path, "readme_decisions", "Decisions", 4),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "Refusing to overwrite" not in err
    assert sorted(_node_ids(graph_path)) == ["readme_decisions", "readme_overview"]


def test_a_merge_is_refused_next_to_a_shared_type_pair_renamed_apart(monkeypatch, tmp_path, capsys):
    """F1: two files each mint the module id ``setup``; dedup renames them
    apart (``a_setup``/``b_setup``). That rename must not cancel the real
    merge of a saved id in the same run."""
    from graphify.build import build

    setup_a = _doc(tmp_path, "setup", "setup", 1, source="a/setup.md", type="module")
    setup_b = _doc(tmp_path, "setup", "setup", 1, source="b/setup.md", type="module")
    renamed = build([{"nodes": [dict(setup_a), dict(setup_b)], "edges": [], "hyperedges": []}],
                    root=str(tmp_path))
    assert {"a_setup", "b_setup"} <= set(renamed.nodes)

    nodes = _notes(tmp_path) + [setup_a, setup_b]
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "setup.md").write_text("# setup\n", encoding="utf-8")
    graph_path = _arm(monkeypatch, tmp_path, nodes=nodes)
    saved = _notes(tmp_path)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    line = _error_line(err)
    assert "readme_decisions_a" in line or "readme_decisions_b" in line
    assert "Refusing to overwrite" in line
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_the_refusal_names_up_to_20_merged_ids_and_the_total(monkeypatch, tmp_path, capsys):
    words = [
        "apple", "bridge", "candle", "dolphin", "engine", "forest", "guitar",
        "harbor", "island", "jacket", "kettle", "lantern", "meadow", "needle",
        "orchid", "pepper", "quartz", "rocket", "saddle", "tunnel", "umbrella",
        "violin", "walnut", "yogurt", "zipper",
    ]
    nodes = []
    for i, word in enumerate(words):
        nodes.append(_doc(tmp_path, f"readme_{word}_a", word.title(), 2 * i + 1))
        nodes.append(_doc(tmp_path, f"readme_{word}_b", word.title(), 2 * i + 2))
    graph_path = _arm(monkeypatch, tmp_path, nodes=nodes)
    _write_graph(graph_path, nodes, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    line = _error_line(err)
    named = [n["id"] for n in nodes if n["id"] in line]
    assert len(named) == 20
    assert "25" in line
    assert "--allow-dedup-shrink" in line
    assert "Refusing to overwrite" in line
    assert len(_node_ids(graph_path)) == 50


def test_a_deletion_and_a_merge_in_one_run_refuse_the_merge(monkeypatch, tmp_path, capsys):
    """gone.md was deleted and dedup merged a saved id. The deletion alone
    writes (test_a_deleted_file_still_writes); the merge is still refused."""
    gone = _doc(tmp_path, "gone_notes", "Gone notes", 1, source="gone.md")
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path))
    saved = _notes(tmp_path) + [gone]
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    line = _error_line(err)
    assert "readme_decisions_a" in line or "readme_decisions_b" in line
    assert "gone_notes" not in line
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def _concept(corpus, nid, label, source, line):
    return _doc(corpus, nid, label, line, source=source, file_type="concept")


def test_a_saved_id_merged_into_a_survivor_the_prune_removes_is_refused(monkeypatch, tmp_path, capsys):
    """P1: gone.md was deleted. Its saved concept is protected, so it wins the
    merge with README's saved concept, and then the prune removes it. README's
    concept was merged away even though its survivor is gone."""
    saved = [
        _concept(tmp_path, "readme_overview", "Overview of the notes", "README.md", 1),
        _concept(tmp_path, "readme_retry_backoff_policy", "Retry backoff policy", "README.md", 2),
        _concept(tmp_path, "gone_retry_backoff_policy", "Retry backoff policy", "gone.md", 1),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=saved[:2])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "readme_retry_backoff_policy" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def _guide_nodes(corpus, prefix, *, absolute):
    (corpus / "docs").mkdir(exist_ok=True)
    (corpus / "docs" / "guide.md").write_text("# Guide\nDecisions.\n", encoding="utf-8")
    source = str(corpus / "docs" / "guide.md") if absolute else "docs/guide.md"
    return [
        {"id": f"{prefix}guide_{suffix}", "label": label, "file_type": "document",
         "source_file": source, "source_location": f"L{line}", "_origin": "semantic"}
        for suffix, label, line in (("a", "Decisions", 1), ("b", "Decisions", 2), ("overview", "Overview", 3))
    ]


def test_a_merge_is_refused_when_the_saved_id_is_a_legacy_stem(monkeypatch, tmp_path, capsys):
    """P2a: graph.json holds the legacy id ``guide_b``; this run emits the
    canonical ``docs_guide_b`` and dedup merges it into ``docs_guide_a``."""
    saved = _guide_nodes(tmp_path, "", absolute=False)
    graph_path = _arm(monkeypatch, tmp_path, nodes=_guide_nodes(tmp_path, "docs_", absolute=True))
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_merge_is_refused_when_the_run_emits_legacy_stems(monkeypatch, tmp_path, capsys):
    """P2b: graph.json holds canonical ``docs_guide_b``; this run emits legacy
    ``guide_b``, dedup merges it, and build_from_json rekeys the survivor."""
    saved = _guide_nodes(tmp_path, "docs_", absolute=False)
    graph_path = _arm(monkeypatch, tmp_path, nodes=_guide_nodes(tmp_path, "", absolute=True))
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "docs_guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_merge_of_numeric_saved_ids_is_refused(monkeypatch, tmp_path, capsys):
    """P2-numeric: graph.json holds int ids 22 and 23. build() makes them str
    before dedup, which merges "23" into "22"."""
    saved = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        {**_doc(tmp_path, 22, "Decisions", 1, source="GUIDE.md"), "source_file": "GUIDE.md"},
        {**_doc(tmp_path, 23, "Decisions", 2, source="GUIDE.md"), "source_file": "GUIDE.md"},
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=saved[:1])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "dropped 1 saved node(s): 23." in _error_line(err)


def test_a_saved_graph_with_unhashable_ids_does_not_crash_the_guard(monkeypatch, tmp_path):
    """P3: graph.json holds a list id and a dict id; dedup merges two fresh
    records. No saved id is merged away, so the forced write proceeds."""
    saved = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        _doc(tmp_path, ["bad", "list"], "Weird list", 5),
        _doc(tmp_path, {"bad": "dict"}, "Weird dict", 6),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path), extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    assert code in (None, 0)
    assert "readme_overview" in _node_ids(graph_path)


def _two_guides(corpus):
    (corpus / "docs").mkdir(exist_ok=True)
    for path in (corpus / "guide.md", corpus / "docs" / "guide.md"):
        path.write_text("# Guide\ntext\n", encoding="utf-8")
    return [
        _doc(corpus, "guide_a", "Decisions", 1, source="guide.md"),
        _doc(corpus, "guide_b", "Decisions", 2, source="guide.md"),
        # docs/guide.md's legacy short-stem id collides with the root file's id
        _doc(corpus, "guide_b", "Setup notes", 1, source="docs/guide.md"),
    ]


def test_a_merge_is_refused_when_another_file_rekeys_the_same_id(monkeypatch, tmp_path, capsys):
    """R2-A: root guide.md and docs/guide.md both emit ``guide_b``. Only the
    docs record is rekeyed to ``docs_guide_b``; dedup merges the root one."""
    saved = [
        {**_doc(tmp_path, "guide_a", "Decisions", 1), "source_file": "guide.md"},
        {**_doc(tmp_path, "guide_b", "Decision log", 2), "source_file": "guide.md"},
        {**_doc(tmp_path, "docs_guide_setup_notes", "Setup notes", 1), "source_file": "docs/guide.md"},
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=_two_guides(tmp_path))
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_merge_is_refused_when_the_saved_graph_has_absolute_paths(monkeypatch, tmp_path, capsys):
    """R2-C: graph.json holds legacy ``guide_b`` with an absolute source_file.
    Only the scan root can turn it into ``docs_guide_b``."""
    saved = _guide_nodes(tmp_path, "", absolute=True)
    graph_path = _arm(monkeypatch, tmp_path, nodes=_guide_nodes(tmp_path, "docs_", absolute=True))
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_merge_is_refused_when_the_saved_page_has_a_doc_twin(monkeypatch, tmp_path, capsys):
    """R2-D: graph.json holds the legacy page ``guide`` and its
    ``docs_guide_doc`` twin. This run's ``docs_guide`` page (the stem form of
    ``guide``) is merged into ``docs_guide_x``."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\ntext\n", encoding="utf-8")
    absf = str(tmp_path / "docs" / "guide.md")

    def page(nid, label, line, source, **extra):
        return {**_doc(tmp_path, nid, label, line), "source_file": source, **extra}

    saved = [
        page("guide", "Guide", 1, "docs/guide.md", node_kind="page"),
        page("docs_guide_doc", "Guide", 1, "docs/guide.md"),
        page("docs_guide_x", "Guide intro", 2, "docs/guide.md"),
    ]
    fresh = [
        page("docs_guide", "Guide", 1, absf, node_kind="page"),
        page("docs_guide_x", "Guide", 2, absf, description="richer", summary="more", tags=["t"]),
        page("docs_guide_other", "Other section", 3, absf),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide" in _error_line(err).split("saved node(s):")[1]
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_an_id_collision_drop_of_a_saved_node_is_refused(monkeypatch, tmp_path, capsys):
    """R3-A: guide.md and docs/guide.md both emit ``guide_b``. Dedup's id
    collision pass drops the docs record, which graph.json holds as
    ``docs_guide_b``. No label merge happens at all."""
    fresh = _two_guides(tmp_path)
    fresh = [fresh[1], fresh[2]]
    saved = [
        {**_doc(tmp_path, "guide_b", "Decisions", 1), "source_file": "guide.md"},
        {**_doc(tmp_path, "docs_guide_b", "Setup notes", 1), "source_file": "docs/guide.md"},
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "docs_guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_merge_is_refused_when_another_file_emits_the_saved_raw_id(monkeypatch, tmp_path, capsys):
    """R3-B(i): graph.json holds legacy ``guide_b`` of docs/guide.md, which
    this run emits as ``docs_guide_b`` and dedup merges. A new, unrelated
    ``guide_b`` from guide.md is not the saved node."""
    docs = _guide_nodes(tmp_path, "", absolute=False)[:2]
    fresh = _guide_nodes(tmp_path, "docs_", absolute=True)[:2]
    (tmp_path / "guide.md").write_text("# Guide\ntext\n", encoding="utf-8")
    fresh.append(_doc(tmp_path, "guide_b", "Unrelated root topic", 1, source="guide.md"))
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, docs, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in docs]


def test_a_deleted_file_whose_saved_id_another_file_merges_still_writes(monkeypatch, tmp_path, capsys):
    """R3-B(ii): docs/guide.md was deleted; graph.json holds its legacy
    ``guide_b``. guide.md emits a fresh ``guide_b`` that dedup merges. That is
    not the saved node, so the deletion writes."""
    (tmp_path / "guide.md").write_text("# Guide\ntext\n", encoding="utf-8")
    saved = [
        {**_doc(tmp_path, "guide_a", "Decisions", 1), "source_file": "guide.md"},
        {**_doc(tmp_path, "guide_b", "Setup notes", 1), "source_file": "docs/guide.md"},
    ]
    fresh = [
        _doc(tmp_path, "guide_a", "Decisions", 1, source="guide.md"),
        _doc(tmp_path, "guide_b", "Decisions", 2, source="guide.md"),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "Refusing to overwrite" not in err


def test_a_merge_is_refused_when_the_saved_node_uses_a_path_alias(monkeypatch, tmp_path, capsys):
    """R3-C: graph.json nodes carry the legacy ``path`` key, not ``source_file``."""
    saved = _guide_nodes(tmp_path, "", absolute=False)[:2]
    for node in saved:
        node["path"] = node.pop("source_file")
    graph_path = _arm(monkeypatch, tmp_path, nodes=_guide_nodes(tmp_path, "docs_", absolute=True)[:2])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_first_extract_with_no_saved_graph_writes_the_merged_graph(monkeypatch, tmp_path):
    """Dedup merges, but there is no graph.json to lose an id from."""
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path))
    graph_path.unlink()
    code = _run()
    assert code in (None, 0)
    assert len(_node_ids(graph_path)) == 2


def test_a_ghost_fold_is_not_reported_as_a_dedup_merge():
    """build_from_json folds a semantic ghost into its AST twin (#1145). That
    fold is on `_dedup_remap` for the #479 guard, but it is not an entity
    dedup merge, so the #3774 guard must not see it."""
    from graphify.build import build, take_shrink_accounting

    ast = {"id": "src_a_foo", "label": "foo()", "file_type": "code",
           "source_file": "src/a.py", "source_location": "L3", "_origin": "ast"}
    ghost = {"id": "foo_concept", "label": "foo()", "file_type": "code",
             "source_file": "src/a.py", "_origin": "semantic"}
    G = build([{"nodes": [ast, ghost], "edges": [], "hyperedges": []}])
    assert G.graph.get("_dedup_remap") == {"foo_concept": "src_a_foo"}
    assert take_shrink_accounting(G) == (0, 0, [])
    assert take_shrink_accounting(object()) == (0, 0, [])


def test_deduplicate_entities_reports_every_record_it_removes():
    """A label merge and an id-collision drop are both reported, each record
    with the id dedup saw and its source_file. remap_out is unchanged."""
    from graphify.dedup import deduplicate_entities

    def rec(nid, label, source):
        return {"id": nid, "label": label, "file_type": "document",
                "source_file": source, "_origin": "semantic"}

    nodes = [rec("guide_b", "Decisions", "guide.md"), rec("guide_b", "Setup notes", "docs/guide.md"),
             rec("notes_a", "Overview", "notes.md"), rec("notes_b", "Overview", "notes.md")]
    remap: dict = {}
    removed: list = []
    deduplicate_entities(nodes, [], communities={}, root=".", remap_out=remap, removed_out=removed)
    assert remap == {"notes_b": "notes_a"}
    assert sorted((r["id"], r["source_file"]) for r in removed) == [
        ("guide_b", "docs/guide.md"), ("notes_b", "notes.md"),
    ]


def test_a_merge_is_refused_when_the_run_spells_the_file_differently(monkeypatch, tmp_path, capsys):
    """N1: graph.json records README.md; this run spells it ``./README.md``."""
    saved = [
        {**_doc(tmp_path, "readme_decisions_a", "Decisions", 1), "source_file": "README.md"},
        {**_doc(tmp_path, "readme_decisions_b", "Decision log", 2), "source_file": "README.md"},
    ]
    fresh = [{**node, "label": "Decisions", "source_file": "./README.md"} for node in saved]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "readme_decisions_" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_deduplicate_entities_reports_the_extension_renamed_id():
    """N2: guide.md and guide.rst both mint ``guide_b``; the collision pass
    renames guide.md's to ``guide_md_b``, which a label merge then removes."""
    from graphify.dedup import deduplicate_entities

    def concept(nid, label, source, **extra):
        return {"id": nid, "label": label, "file_type": "concept",
                "source_file": source, "_origin": "semantic", **extra}

    nodes = [
        concept("guide_a", "Retry backoff policy", "guide.md", description="d", summary="s", tags=["t"]),
        concept("guide_b", "Retry backoff policy", "guide.md"),
        concept("guide_b", "Unrelated rst topic", "guide.rst"),
    ]
    removed: list = []
    out, _ = deduplicate_entities(nodes, [], communities={}, root=".", removed_out=removed)
    assert [(r["id"], r["source_file"]) for r in removed] == [("guide_md_b", "guide.md")]
    # nothing private reaches the surviving nodes
    assert all(set(n) <= set(nodes[0]) | {"id"} for n in out)


def test_a_merge_after_an_extension_rename_is_refused(monkeypatch, tmp_path, capsys):
    """N2 end to end: saved ``guide_b``@guide.md is merged after the rename."""
    (tmp_path / "guide.md").write_text("# g\n", encoding="utf-8")
    (tmp_path / "guide.rst").write_text("g\n", encoding="utf-8")

    def concept(nid, label, source, line, **extra):
        return {**_doc(tmp_path, nid, label, line, source=source), "file_type": "concept", **extra}

    saved = [
        {**concept("guide_a", "Retry backoff policy", "guide.md", 1), "source_file": "guide.md"},
        {**concept("guide_b", "Retry backoff policy v2", "guide.md", 2), "source_file": "guide.md"},
    ]
    fresh = [
        concept("guide_a", "Retry backoff policy", "guide.md", 1, description="d", summary="s", tags=["t"]),
        concept("guide_b", "Retry backoff policy", "guide.md", 2),
        concept("guide_b", "Unrelated rst topic", "guide.rst", 1),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_b" in _error_line(err)
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_a_deleted_legacy_source_node_does_not_block_another_files_merge(monkeypatch, tmp_path, capsys):
    """N3 end to end: the saved node of deleted docs/guide.md uses ``source``;
    guide.md's fresh ``guide_b`` is merged. The write proceeds."""
    (tmp_path / "guide.md").write_text("# g\n", encoding="utf-8")
    legacy = {**_doc(tmp_path, "guide_b", "Setup notes", 1), "source": "docs/guide.md"}
    del legacy["source_file"]
    saved = [{**_doc(tmp_path, "guide_a", "Decisions", 1), "source_file": "guide.md"}, legacy]
    fresh = [
        _doc(tmp_path, "guide_a", "Decisions", 1, source="guide.md", description="d", summary="s", tags=["t"]),
        _doc(tmp_path, "guide_b", "Decisions", 2, source="guide.md"),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "Refusing to overwrite" not in err


def test_deduplicate_entities_reports_both_renamed_records_through_a_collision_merge():
    """N2: guide.md mints ``guide_b`` twice and guide.rst once. Both guide.md
    records are renamed to ``guide_md_b``; the same-id pass drops one and
    fills the survivor from it (a new dict); a label merge then removes the
    survivor. Both are reported under the id dedup saw, with their file."""
    from graphify.dedup import deduplicate_entities

    def concept(nid, label, source, **extra):
        return {"id": nid, "label": label, "file_type": "concept",
                "source_file": source, "_origin": "semantic", **extra}

    nodes = [
        concept("guide_a", "Retry backoff policy", "guide.md", description="d", summary="s", tags=["t"]),
        concept("guide_b", "Retry backoff policy", "guide.md", note="n"),
        concept("guide_b", "Retry backoff policy", "guide.md", extra="e"),
        concept("guide_b", "Unrelated rst topic", "guide.rst"),
    ]
    removed: list = []
    deduplicate_entities(nodes, [], communities={}, root=".", removed_out=removed)
    assert [(r["id"], r["source_file"]) for r in removed] == [("guide_md_b", "guide.md")] * 2


def _concept_at(corpus, nid, label, source, line, **extra):
    """A semantic concept record whose file is ``corpus/source``."""
    path = corpus / source
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("x\n", encoding="utf-8")
    return {**_doc(corpus, nid, label, line, source=source), "file_type": "concept", **extra}


def _saved_at(node, source):
    """``node`` as graph.json stores it: ``source_file`` relative."""
    return {**node, "source_file": source}


def test_c1_a_merge_of_a_saved_extension_qualified_id_is_refused(monkeypatch, tmp_path, capsys):
    """C1: an earlier build saved guide.rst's ``guide_b`` as ``guide_rst_b``
    (guide.md minted ``guide_b`` too). guide.rst emits ``guide_b`` again and
    dedup merges it into ``guide_a``."""
    rich = {"description": "d", "summary": "s", "tags": ["t"]}
    fresh = [
        _concept_at(tmp_path, "guide_a", "Retry backoff policy", "guide.rst", 1, **rich),
        _concept_at(tmp_path, "guide_b", "Retry backoff policy", "guide.rst", 2),
    ]
    saved = [
        _saved_at(fresh[0], "guide.rst"),
        # a build gave it its uid before the collision qualified its id
        _saved_at({**fresh[1], "id": "guide_rst_b", "label": "Retry backoff policy v2",
                   "uid": _uid_of(fresh[1])}, "guide.rst"),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "guide_rst_b" in _error_line(err)


def test_c2_a_merge_is_refused_when_the_run_spells_the_path_with_dot_dot(monkeypatch, tmp_path, capsys):
    """C2: graph.json holds ``docs_guide_b``; a fresh fragment emits legacy
    ``guide_b`` with source ``docs/../docs/guide.md`` and dedup merges it."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("x\n", encoding="utf-8")
    fresh = [
        {**_doc(tmp_path, nid, "Decisions", line), "source_file": "docs/../docs/guide.md"}
        for nid, line in (("guide_a", 1), ("guide_b", 2))
    ]
    saved = [_saved_at({**node, "id": "docs_" + node["id"]}, "docs/guide.md") for node in fresh]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "docs_guide_" in _error_line(err)


def test_c3_a_duplicate_dropped_after_an_extension_rename_does_not_refuse(monkeypatch, tmp_path, capsys):
    """C3: graph.json holds guide.rst's ``guide_b``. guide.rst emits it twice
    and a new guide.md mints ``guide_b`` too: dedup renames both RST records to
    ``guide_rst_b`` and drops the duplicate. The node survives as
    ``guide_rst_b``; nothing saved was lost."""
    saved_node = _concept_at(tmp_path, "guide_b", "Setup notes", "guide.rst", 1)
    fresh = [
        saved_node,
        {**saved_node, "source_location": "L2"},
        _concept_at(tmp_path, "guide_b", "Decisions", "guide.md", 1),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [_saved_at(saved_node, "guide.rst")])
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "guide_rst_b" in _node_ids(graph_path)


def test_c4_a_collision_drop_of_a_legacy_source_record_is_refused(monkeypatch, tmp_path, capsys):
    """C4: a fresh record with the legacy ``source`` field loses an id
    collision to guide.md's ``guide_b``, so build_from_json never folds its
    field. graph.json holds that node as ``docs_guide_b``."""
    legacy = _concept_at(tmp_path, "guide_b", "Setup notes", "docs/guide.md", 1)
    legacy["source"] = legacy.pop("source_file")
    fresh = [_concept_at(tmp_path, "guide_b", "Decisions", "guide.md", 1), legacy]
    saved = [
        _saved_at(fresh[0], "guide.md"),
        _saved_at({**legacy, "id": "docs_guide_b"}, "docs/guide.md"),
    ]
    del saved[1]["source"]
    # --force: a full build; an incremental one carries the saved node over
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "docs_guide_b" in _error_line(err)


def test_c5_a_sourceless_saved_node_is_not_the_file_records_dedup_merges(monkeypatch, tmp_path, capsys):
    """C5: graph.json holds ``guide_b`` with no source_file. A fresh
    ``guide_b`` from docs/guide.md is merged. A node with no file is keyed by
    its full id, a record with a file by its file and label: two entities,
    and dedup removed the fresh one only, so the write proceeds (the saved
    sourceless node is gone because this extraction no longer emits it)."""
    rich = {"description": "d", "summary": "s", "tags": ["t"]}
    fresh = [
        _concept_at(tmp_path, "guide_a", "Decisions", "docs/guide.md", 1, **rich),
        _concept_at(tmp_path, "guide_b", "Decisions", "docs/guide.md", 2),
    ]
    sourceless = {k: v for k, v in fresh[1].items() if k != "source_file"}
    saved = [_saved_at({**fresh[0], "id": "docs_guide_a"}, "docs/guide.md"), sourceless]
    # --force: a full build, so the saved records do not enter dedup themselves
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "Refusing to overwrite" not in err


def test_d1_a_shared_module_dropped_in_an_id_collision_does_not_refuse(monkeypatch, tmp_path, capsys):
    """D1: b.swift imports Foundation, so graph.json holds the module node
    ``foundation``. A new a.swift imports it too; dedup keeps one copy of the
    shared module and drops the other. Nothing saved is lost to dedup: the
    graph grows. The ``Date`` stub both files reference is renamed apart by
    an id collision instead, as a full build of both files names it: the
    incremental run re-extracts b.swift, its other user, too."""
    swift = "import Foundation\n\nfunc {name}() -> Date {{ return Date() }}\n"
    (tmp_path / "b.swift").write_text(swift.format(name="bee"), encoding="utf-8")
    graph_path = _arm(monkeypatch, tmp_path, nodes=[])
    graph_path.unlink()
    assert _run() in (None, 0)
    before = set(_node_ids(graph_path))
    assert "foundation" in before
    (tmp_path / "a.swift").write_text(swift.format(name="ay"), encoding="utf-8")
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    after = set(_node_ids(graph_path))
    assert before - {"date"} <= after
    assert {"a_swift_date", "b_swift_date"} <= after


def test_d2_a_merge_of_an_extension_qualified_sibling_is_refused(monkeypatch, tmp_path, capsys):
    """D2: README.md holds two distinct nodes, ``readme_retry`` and
    ``readme_md_retry``. This run gives them one label and dedup merges them
    (U2: the id names the entity, not the reworded label)."""
    saved = [_doc(tmp_path, "readme_retry", "Retry", 1),
             _doc(tmp_path, "readme_md_retry", "Retry policy for markdown", 2)]
    fresh = [_doc(tmp_path, "readme_retry", "Retry", 1),
             _doc(tmp_path, "readme_md_retry", "Retry", 2)]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    line = _error_line(err)
    assert "readme_retry" in line or "readme_md_retry" in line
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_d3_a_merged_page_is_refused_next_to_a_heading_named_doc(monkeypatch, tmp_path, capsys):
    """D3: README.md's page ``readme`` and a distinct heading ``readme_doc``
    (a section titled "Doc"). Dedup merges the page into a richer node of the
    same label; the heading is not the page."""
    saved = [
        _doc(tmp_path, "readme", "Notes", 1, node_kind="page"),
        _doc(tmp_path, "readme_doc", "Doc", 5, node_kind="heading"),
        _doc(tmp_path, "readme_notes", "Notes section", 2),
    ]
    fresh = [
        _doc(tmp_path, "readme", "Notes", 1, node_kind="page"),
        _doc(tmp_path, "readme_doc", "Doc", 5, node_kind="heading"),
        _doc(tmp_path, "readme_notes", "Notes", 2, description="d", summary="s", tags=["t"],
             node_kind="section", extra1="x", extra2="y"),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "readme" in _error_line(err).split(":")[2]
    assert _node_ids(graph_path) == [n["id"] for n in saved]


def test_d4_a_merged_reference_stub_is_refused(monkeypatch, tmp_path, capsys):
    """D4: notes.md's reference to engine.py's ``engine_run`` was saved as the
    stub ``notes__ref__engine_run``. engine.py is gone, so the stub comes back
    as raw ``engine_run`` and dedup merges it into a richer notes.md node."""
    stub = {"metadata": {"graphify_reference_stub": True}}
    fresh = [
        _concept_at(tmp_path, "engine_run", "Engine run loop", "notes.md", 3, **stub),
        _concept_at(tmp_path, "notes_engine_run_loop", "Engine run loop", "notes.md", 1,
                    description="d", summary="s", tags=["t"], extra1="x"),
    ]
    saved = [
        {"id": "engine_run", "label": "run()", "file_type": "code", "source_file": "engine.py",
         "source_location": "L1", "_origin": "ast"},
        # a build gave the stub its uid before the collision renamed it
        _saved_at({**fresh[0], "id": "notes__ref__engine_run", "uid": _uid_of(fresh[0])}, "notes.md"),
        _saved_at({**fresh[1], "label": "Engine run loop overview"}, "notes.md"),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "notes__ref__engine_run" in _error_line(err)


def test_d5_a_saved_source_file_that_is_not_a_string_does_not_crash(monkeypatch, tmp_path, capsys):
    """D5: graph.json holds nodes whose source_file is a list and a dict. A
    forced run where dedup merges two fresh twins reaches the guard. Such a
    node is keyed as a node with no file; dedup removed none of them."""
    fresh = _notes(tmp_path)
    saved = [
        _saved_at(fresh[2], "README.md"),
        {"id": "weird_list", "label": "W", "file_type": "document", "source_file": ["README.md"]},
        {"id": "weird_dict", "label": "W2", "file_type": "document", "source_file": {"p": "README.md"}},
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "readme_overview" in _node_ids(graph_path)


def test_a_merge_and_a_lost_symbol_in_one_file_refuse_the_merge_only(monkeypatch, tmp_path, capsys):
    """README.md lost its "Lost" section, and dedup merged the saved twins
    readme_decisions_a and readme_decisions_b (one uid, two saved nodes).
    The merge is refused and names readme_decisions_b alone: the lost
    section is extraction's, which the file rule also listed (#5975)."""
    saved = _notes(tmp_path) + [_doc(tmp_path, "readme_lost", "Lost", 4)]
    # as many records as saved nodes, so the per-file semantic shrink check is quiet
    fresh = _notes(tmp_path) + [_doc(tmp_path, "readme_overview", "Overview", 5)]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "dropped 1 saved node(s): readme_decisions_b." in _error_line(err)
    assert "readme_lost" in _node_ids(graph_path)


def test_5975_a_lost_symbol_in_a_file_without_a_dedup_removal_writes(monkeypatch, tmp_path, capsys):
    """#5975: README.md lost a symbol; dedup merged two new records of
    GUIDE.md. No dedup removal touched README.md, so the write proceeds."""
    saved = [_doc(tmp_path, "readme_overview", "Overview", 1),
             _doc(tmp_path, "readme_lost", "Lost", 2)]
    fresh = [_doc(tmp_path, "readme_overview", "Overview", 1),
             # as many README.md records as saved nodes: no per-file semantic shrink
             _doc(tmp_path, "readme_overview", "Overview", 3),
             _doc(tmp_path, "guide_setup_a", "Setup", 1, source="GUIDE.md"),
             _doc(tmp_path, "guide_setup_b", "Setup", 2, source="GUIDE.md")]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "readme_lost" not in _node_ids(graph_path)


def _stub(monkeypatch, nodes):
    """Let the stubbed semantic pass return ``nodes`` from now on, as
    :func:`_arm`'s stub does."""
    def _stub_corpus(paths, **kwargs):
        on_chunk = kwargs.get("on_chunk_done")
        if on_chunk:
            on_chunk(0, 1, {"nodes": [], "edges": [], "hyperedges": []})
        return {"nodes": [dict(n) for n in nodes], "edges": [], "hyperedges": [],
                "input_tokens": 10, "output_tokens": 5}

    monkeypatch.setattr("graphify.llm.extract_corpus_parallel", _stub_corpus)


def _saved_nodes(path):
    return json.loads(path.read_text(encoding="utf-8"))["nodes"]


def test_e1_a_shared_module_replaced_by_one_of_another_case_is_refused(monkeypatch, tmp_path, capsys):
    """E1 (decision logged): b.swift has ``import foundation``; a new a.swift
    has ``import Foundation``. Both mint the id ``foundation`` and dedup keeps
    a.swift's. Swift module names are case-sensitive, so the saved module is
    another entity than the survivor, and it is gone."""
    swift = "import {module}\n\nfunc {name}() -> Int {{ return 1 }}\n"
    (tmp_path / "b.swift").write_text(swift.format(module="foundation", name="bee"), encoding="utf-8")
    graph_path = _arm(monkeypatch, tmp_path, nodes=[])
    graph_path.unlink()
    assert _run() in (None, 0)
    (tmp_path / "a.swift").write_text(swift.format(module="Foundation", name="ay"), encoding="utf-8")
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "foundation" in _error_line(err)


def test_e2_a_saved_node_renamed_apart_by_an_id_collision_writes(monkeypatch, tmp_path, capsys):
    """E2: graph.json holds guide.rst's ``guide_b``; a new guide.md emits the
    same id, so the collision pass renames guide.rst's to ``guide_rst_b``.
    Two fresh concepts also merge in guide.rst. Nothing saved is lost."""
    fresh = [
        _concept_at(tmp_path, "guide_b", "Setup notes", "guide.rst", 1),
        _concept_at(tmp_path, "guide_retry_a", "Retry policy", "guide.rst", 2, **_RICH),
        _concept_at(tmp_path, "guide_retry_b", "Retry policy", "guide.rst", 3),
        _concept_at(tmp_path, "guide_b", "Decisions", "guide.md", 1),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [_saved_at(fresh[0], "guide.rst")], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "guide_rst_b" in _node_ids(graph_path)


def test_e3_a_saved_page_folded_into_its_new_doc_twin_writes(monkeypatch, tmp_path, capsys):
    """E3: graph.json holds only README.md's page ``readme``. This run also
    emits its ``readme_doc`` twin, which the page folds into, and merges two
    fresh concepts of README.md. The page is still there."""
    page = _doc(tmp_path, "readme", "README.md", 1, node_kind="page")
    fresh = [
        page,
        _doc(tmp_path, "readme_doc", "Readme notes", 1),
        _doc(tmp_path, "readme_retry_a", "Retry policy", 2, **_RICH),
        _doc(tmp_path, "readme_retry_b", "Retry policy", 3),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [_saved_at(page, "README.md")], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "readme_doc" in _node_ids(graph_path)


def test_e4_a_shared_module_kept_from_another_file_writes(monkeypatch, tmp_path, capsys):
    """E4: b.swift supplied the saved module ``foundation``; a new a.swift
    imports it too and dedup keeps one copy. b.py's two same docstrings give
    this run another live dedup removal. The shared module is one entity
    whichever file's copy survives."""
    swift = "import Foundation\n\nfunc {name}() -> Int {{ return 1 }}\n"
    (tmp_path / "b.swift").write_text(swift.format(name="bee"), encoding="utf-8")
    doc = '    """Retries back off on failure."""\n'
    (tmp_path / "b.py").write_text(f"def f():\n{doc}    return 1\n\n\ndef g():\n{doc}    return 2\n",
                                   encoding="utf-8")
    graph_path = _arm(monkeypatch, tmp_path, nodes=[])
    graph_path.unlink()
    assert _run() in (None, 0)
    before = {n["id"]: n["uid"] for n in _saved_nodes(graph_path)}
    (tmp_path / "a.swift").write_text(swift.format(name="ay"), encoding="utf-8")
    (tmp_path / "b.py").write_text((tmp_path / "b.py").read_text(encoding="utf-8") + "\n# edited\n",
                                   encoding="utf-8")
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    after = {n["id"]: n["uid"] for n in _saved_nodes(graph_path)}
    assert after["foundation"] == before["foundation"]


def test_e5_an_excluded_symlink_beside_a_merge_in_its_target_writes(monkeypatch, tmp_path, capsys):
    """E5: alias.md is an in-root symlink to target.md, indexed as its own
    file. The next run excludes alias.md and merges two fresh concepts in
    target.md. The alias nodes were pruned by the exclusion, not by dedup."""
    target = tmp_path / "target.md"
    target.write_text("# Target\nRetry policy.\n", encoding="utf-8")
    try:
        (tmp_path / "alias.md").symlink_to(target)
    except OSError:
        pytest.skip("cannot create a symlink here")
    run1 = [_doc(tmp_path, "target_overview", "Target overview", 1, source="target.md"),
            _doc(tmp_path, "alias_overview", "Alias overview", 1, source="alias.md")]
    graph_path = _arm(monkeypatch, tmp_path, nodes=run1)
    graph_path.unlink()
    assert _run() in (None, 0)
    assert "alias_overview" in _node_ids(graph_path)
    (tmp_path / ".graphifyignore").write_text("alias.md\n", encoding="utf-8")
    target.write_text("# Target\nRetry policy.\nMore.\n", encoding="utf-8")
    _stub(monkeypatch, [
        run1[0],
        _doc(tmp_path, "target_retry_a", "Retry policy", 2, source="target.md", **_RICH),
        _doc(tmp_path, "target_retry_b", "Retry policy", 3, source="target.md"),
    ])
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "alias_overview" not in _node_ids(graph_path)


def test_the_first_run_after_the_upgrade_writes_a_5975_shrink(monkeypatch, tmp_path, capsys):
    """#5975 on a graph.json without uids: README.md lost "Lost" and emits
    ``readme_decisions`` twice. The graph shrinks 3 -> 2 and dedup removed a
    record, which the old node-count rule refused; upgraded on load, the
    saved graph shows no saved node dedup removed, so the write proceeds."""
    saved = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        _doc(tmp_path, "readme_decisions", "Decisions", 2),
        _doc(tmp_path, "readme_lost", "Lost", 3),
    ]
    fresh = [
        _doc(tmp_path, "readme_overview", "Overview", 1),
        _doc(tmp_path, "readme_decisions", "Decisions", 2),
        _doc(tmp_path, "readme_decisions", "Decisions", 4),
    ]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "Refusing to overwrite" not in err
    assert sorted(_node_ids(graph_path)) == ["readme_decisions", "readme_overview"]
    assert all(n["uid"].startswith("1:") for n in _saved_nodes(graph_path))


def test_a_graph_without_uids_whose_saved_nodes_survive_writes(monkeypatch, tmp_path, capsys):
    """graph.json has no uids and one node; this run merges two fresh
    records. The saved node survives, so nothing saved was removed."""
    fresh = _notes(tmp_path)
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [fresh[2]])
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert len(_node_ids(graph_path)) == 2


def test_uids_are_written_and_untouched_nodes_keep_them(monkeypatch, tmp_path, capsys):
    """Every node in graph.json carries a ``1:`` uid, and a second run that
    re-extracts only README.md leaves a.py's nodes' uids as they were."""
    (tmp_path / "a.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path)[2:])
    graph_path.unlink()
    assert _run() in (None, 0)
    first = {n["id"]: n.get("uid") for n in _saved_nodes(graph_path)}
    assert first and all(isinstance(u, str) and u.startswith("1:") for u in first.values())
    (tmp_path / "README.md").write_text("# Notes\nChanged.\n", encoding="utf-8")
    assert _run() in (None, 0), capsys.readouterr().err
    second = {n["id"]: n.get("uid") for n in _saved_nodes(graph_path)}
    code_ids = [nid for nid in first if nid.startswith("a")]
    assert code_ids and all(second[nid] == first[nid] for nid in code_ids)
    assert second == first


def test_u1_a_merge_of_two_saved_nodes_that_share_a_uid_is_refused(monkeypatch, tmp_path, capsys):
    """U1: a graph written with --no-dedup holds the same-label twins
    readme_decisions_a and readme_decisions_b. This run merges them. Their
    ids give them two uids (U2), so the merged-away one is listed."""
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path))
    _write_graph(graph_path, _notes(tmp_path), uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "dropped 1 saved node(s): readme_decisions_b." in _error_line(err)


def test_u1_two_saved_twins_kept_with_a_third_copy_merged_write(tmp_path):
    """Both saved twins of one uid are in the new graph and dedup merged a
    new third copy of it. The uid had two saved nodes and still has two, so
    the guard lists nothing."""
    from graphify.build import assign_uids, dedup_lost_saved_ids

    saved = [dict(n) for n in _notes(tmp_path)]
    assign_uids(saved, [], str(tmp_path))
    pairs = [(n["id"], n["uid"]) for n in saved]
    assert dedup_lost_saved_ids(saved, pairs, [(saved[0]["uid"], "readme_decisions_c")]) == []


def test_n1_a_merge_is_refused_when_the_run_respells_the_file_case(monkeypatch, tmp_path, capsys):
    """N1/abs: graph.json records README.md; this run spells the same file
    ``<root>/readme.MD`` and merges readme_decisions_b into
    readme_decisions_a. The uid takes the on-disk spelling, so the saved
    node is found."""
    _corpus(tmp_path)
    if not (tmp_path / "readme.MD").exists():
        pytest.skip("case-sensitive file system: readme.MD is another file")
    saved = [
        {**_doc(tmp_path, "readme_decisions_a", "Decisions", 1), "source_file": "README.md"},
        {**_doc(tmp_path, "readme_decisions_b", "Decision log", 2), "source_file": "README.md"},
    ]
    fresh = [{**node, "label": "Decisions", "source_file": str(tmp_path / "readme.MD")}
             for node in saved]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "saved node(s): readme_decisions_b." in _error_line(err)


# ── Codex round 1 on the uid change: reproductions (expected outcome asserted) ──


def test_cx1_1_a_minted_import_stub_without_a_uid_does_not_disable_the_uid_rule(monkeypatch, tmp_path, capsys):
    """[P1] build_from_json mints external import stubs after assign_uids.
    graph.json holds the stub a build minted; were it without a uid, the next
    run would read the graph as legacy and compare counts, and a merge beside
    two new nodes would write."""
    from graphify.build import build

    fresh = _notes(tmp_path) + [_doc(tmp_path, "readme_new_1", "New one", 5),
                                _doc(tmp_path, "readme_new_2", "New two", 6)]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, _notes(tmp_path), uids=True)
    imports = {"source": "readme_decisions_a", "target": "lodash", "relation": "imports_from"}
    G = build([{"nodes": _notes(tmp_path)[:1], "edges": [imports], "hyperedges": []}],
              root=str(tmp_path))
    data = json.loads(graph_path.read_text(encoding="utf-8"))
    data["nodes"].append({"id": "lodash", **G.nodes["lodash"]})
    graph_path.write_text(json.dumps(data), encoding="utf-8")
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "readme_decisions_b" in _error_line(err)


def test_cx1_2_a_heading_ordinal_is_not_a_literal_label_suffix(monkeypatch, tmp_path, capsys):
    """[P2] graph.json (written with --no-dedup) holds two "Notes" headings,
    the second keyed "Notes" + "#2". This run adds a heading labelled
    "Notes#2", which hashes the same, and dedup merges the second "Notes"."""
    def heading(nid, label, line):
        return _doc(tmp_path, nid, label, line, node_kind="heading")

    saved = [heading("readme_notes", "Notes", 3), heading("readme_notes_9", "Notes", 9)]
    fresh = saved + [heading("readme_notes_2", "Notes#2", 12)]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, saved, uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "readme_notes_9" in _error_line(err)


def test_cx1_3_a_page_merged_into_its_doc_twin_writes(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds README.md's page. This run also emits its
    semantic ``readme_doc`` twin of the same label, richer, so entity dedup
    keeps the twin before the doc-twin fold runs. The page survives as the
    twin; nothing is lost."""
    page = _doc(tmp_path, "readme", "README.md", 1, node_kind="page", _origin="ast")
    twin = _doc(tmp_path, "readme_doc", "README.md", 1, **_RICH)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[page, twin])
    _write_graph(graph_path, [_saved_at(page, "README.md")], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err


def test_cx1_4_an_id_built_from_an_absolute_path_is_its_canonical_id(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds ``docs_guide_retries``. This run emits it with
    an absolute source and an id built from that path, and dedup merges it
    into ``docs_guide_a``: the saved node is lost."""
    from graphify.build import make_id
    from graphify.extractors.base import _file_stem

    (tmp_path / "docs").mkdir()
    guide = tmp_path / "docs" / "guide.md"
    guide.write_text("# Guide\n", encoding="utf-8")
    abs_id = make_id(_file_stem(Path(str(guide).replace("\\", "/")))) + "_retries"
    saved = [_doc(tmp_path, "docs_guide_a", "Decisions", 1, source="docs/guide.md"),
             _doc(tmp_path, "docs_guide_retries", "Retries", 2, source="docs/guide.md")]
    fresh = [{**saved[0], **_RICH}, _doc(tmp_path, abs_id, "Decisions", 2, source="docs/guide.md")]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [_saved_at(n, "docs/guide.md") for n in saved], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "docs_guide_retries" in _error_line(err)


def test_cx1_5_a_file_type_alias_is_the_canonical_file_type(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds the concept ``readme_retry``. This run emits it
    as ``file_type: pattern`` (assembly folds it to concept) and dedup
    merges it into ``readme_retry_policy``."""
    def concept(nid, label, line, file_type="concept", **extra):
        return {**_doc(tmp_path, nid, label, line), "file_type": file_type, **extra}

    saved = [concept("readme_retry_policy", "Retry policy", 1), concept("readme_retry", "Retry", 2)]
    fresh = [concept("readme_retry_policy", "Retry policy", 1, **_RICH),
             concept("readme_retry", "Retry policy", 2, file_type="pattern")]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh)
    _write_graph(graph_path, [_saved_at(n, "README.md") for n in saved], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "readme_retry" in _error_line(err)


def test_cx1_8_a_missing_id_of_a_shared_uid_is_not_blamed_on_dedup(monkeypatch, tmp_path, capsys):
    """[P2] graph.json (written with --no-dedup) holds ``guide_b`` and its
    canonical form ``docs_guide_b``: one uid. This run stops emitting
    ``guide_b`` and emits ``docs_guide_b`` twice, a duplicate dedup drops.
    The count falls 2 -> 1, but dedup removed only a copy of the survivor."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    saved = [_doc(tmp_path, "guide_b", "Decisions", 1, source="docs/guide.md"),
             _doc(tmp_path, "docs_guide_b", "Decisions", 1, source="docs/guide.md")]
    copy = _doc(tmp_path, "docs_guide_b", "Decisions", 1, source="docs/guide.md")
    graph_path = _arm(monkeypatch, tmp_path, nodes=[{**copy, **_RICH}, copy])
    _write_graph(graph_path, [_saved_at(n, "docs/guide.md") for n in saved], uids=True)
    assert len({n["uid"] for n in _saved_nodes(graph_path)}) == 1
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err


def test_cx1_9_the_guard_reads_graph_json_once(monkeypatch, tmp_path, capsys):
    """[P3] the guard loads graph.json once, upgrades it and compares by
    uid; it never reads the file again to count its nodes."""
    import graphify.export as export

    def reread(path):
        raise AssertionError(f"graph.json re-read: {path}")

    monkeypatch.setattr(export, "existing_graph_node_count", reread)
    monkeypatch.setattr(export, "_load_existing_graph_nodes", reread)
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path))
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "dropped 1 saved node(s): readme_decisions_b." in _error_line(err), err
    assert len(_node_ids(graph_path)) == 3


def _legacy_id_graph(graph_path, corpus):
    """graph.json of a pre-#1504 build: docs/guide.md's file node is ``guide``."""
    (corpus / "docs").mkdir(exist_ok=True)
    (corpus / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    _write_graph(graph_path, [{"id": nid, "label": label, "file_type": "document",
                               "source_file": "docs/guide.md", "source_location": f"L{line}"}
                              for line, (nid, label) in enumerate(
                                  [("guide", "guide.md"), ("guide_setup", "Setup"), ("guide_notes", "Notes")],
                                  start=1)])
    return graph_path.read_bytes()


@pytest.mark.parametrize("extra_argv", [[], ["--no-cluster"]], ids=["clustered", "no-cluster"])
def test_an_incremental_extract_upgrades_a_legacy_id_graph_with_one_note(monkeypatch, tmp_path, capsys, extra_argv):
    """A legacy short-ID graph is upgraded like any other (D-s): the extract
    writes it with a uid on every node and notes the rebuild once."""
    guide = _doc(tmp_path, "readme_guide", "Guide", 1)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[guide], extra_argv=extra_argv)
    _legacy_id_graph(graph_path, tmp_path)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    notes = [line for line in err.splitlines() if "short node ids" in line]
    assert len(notes) == 1 and "--force --code-only" in notes[0], err
    nodes = _saved_nodes(graph_path)
    assert "guide" in {n["id"] for n in nodes}
    assert all(n["uid"].startswith("1:") for n in nodes)


def test_extract_force_rebuilds_a_legacy_id_graph(monkeypatch, tmp_path, capsys):
    """--force rebuilds a legacy short-ID graph: the saved graph, given uids
    on load, is compared, and dedup's merge of a node it does not hold
    writes. A rebuild notes nothing."""
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path), extra_argv=["--force"])
    _legacy_id_graph(graph_path, tmp_path)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert "short node ids" not in err, err
    nodes = _saved_nodes(graph_path)
    assert "guide" not in {n["id"] for n in nodes}
    assert "readme_overview" in {n["id"] for n in nodes}
    assert all(n["uid"].startswith("1:") for n in nodes)
    from graphify.build import graph_has_legacy_ids

    assert not graph_has_legacy_ids(nodes)


def test_extract_force_rebuilds_a_legacy_graph_with_a_same_name_collision(monkeypatch, tmp_path, capsys):
    """D-s: docs/guide.md and api/guide.md both minted ``guide_setup`` before
    #1504, and the saved graph holds one merged record. Given uids on load,
    it is keyed on its stored docs/guide.md; the --force rebuild emits both
    files' Setup apart, dedup keeps both, and the guard finds nothing lost."""
    for folder in ("docs", "api"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "guide.md").write_text("# Guide\n## Setup\n", encoding="utf-8")
    fresh = [_doc(tmp_path, "docs_guide_setup", "Setup", 2, source="docs/guide.md"),
             _doc(tmp_path, "api_guide_setup", "Setup", 2, source="api/guide.md", **_RICH)]
    graph_path = _arm(monkeypatch, tmp_path, nodes=fresh, extra_argv=["--force"])
    _write_graph(graph_path, [
        {"id": "guide", "label": "guide.md", "file_type": "document", "source_file": "docs/guide.md",
         "source_location": "L1"},
        {"id": "guide_setup", "label": "Setup", "file_type": "document", "source_file": "docs/guide.md",
         "source_location": "L2"},
    ])
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err
    assert {n["id"] for n in _saved_nodes(graph_path)} == {"api_guide_setup", "docs_guide_setup"}


# ── Codex round 2 on the uid change: reproductions (expected outcome asserted) ──


def test_cx2_1_a_merged_legacy_stem_of_a_shared_uid_is_refused(monkeypatch, tmp_path, capsys):
    """[P1] graph.json (a --no-cluster dump) holds ``guide_b`` and its
    canonical form ``docs_guide_b``: one uid. This run emits both and dedup
    merges ``guide_b`` into ``docs_guide_b``: a saved node merged away, 2 -> 1."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    saved = [_doc(tmp_path, "guide_b", "Decisions", 1, source="docs/guide.md"),
             _doc(tmp_path, "docs_guide_b", "Decisions", 1, source="docs/guide.md")]
    graph_path = _arm(monkeypatch, tmp_path, nodes=[{**saved[1], **_RICH}, saved[0]])
    _write_graph(graph_path, [_saved_at(n, "docs/guide.md") for n in saved], uids=True)
    assert len({n["uid"] for n in _saved_nodes(graph_path)}) == 1
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "guide_b" in _error_line(err)


def test_cx2_2_a_saved_page_merged_into_an_absolute_path_twin_writes(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds README.md's page under a relative path. This run
    emits the page under that path and its semantic ``readme_doc`` twin under
    the absolute path; dedup keeps the richer twin. The page survives as the
    twin; nothing is lost."""
    page = _doc(tmp_path, "readme", "README.md", 1, node_kind="page", _origin="ast")
    twin = _doc(tmp_path, "readme_doc", "README.md", 1, **_RICH)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[_saved_at(page, "README.md"), twin])
    _write_graph(graph_path, [_saved_at(page, "README.md")], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err


# ── Codex round 3 on the uid change: reproductions (expected outcome asserted) ──


def _shared_uid_guides(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    return [_doc(tmp_path, "guide_b", "Decisions", 1, source="docs/guide.md"),
            _doc(tmp_path, "docs_guide_b", "Decisions", 1, source="docs/guide.md")]


def test_cx3_1_a_canonical_copy_merged_into_a_rekeyed_survivor_is_refused(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds ``guide_b`` and ``docs_guide_b``: one uid. Dedup
    keeps the richer ``guide_b`` and merges ``docs_guide_b`` into it; assembly
    then rekeys ``guide_b`` to ``docs_guide_b``. A saved node merged away: 2 -> 1."""
    saved = _shared_uid_guides(tmp_path)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[{**saved[0], **_RICH}, saved[1]])
    _write_graph(graph_path, [_saved_at(n, "docs/guide.md") for n in saved], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "guide_b" in _error_line(err)


def test_cx3_1_dropping_a_copy_of_a_rekeyed_survivor_writes(monkeypatch, tmp_path, capsys):
    """[P2] the same graph.json; this run emits ``guide_b`` twice and dedup
    drops a copy. The count falls 2 -> 1 by assembly's rekey, not by dedup."""
    saved = _shared_uid_guides(tmp_path)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[{**saved[0], **_RICH}, saved[0]])
    _write_graph(graph_path, [_saved_at(n, "docs/guide.md") for n in saved], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err


def test_cx3_3_a_page_merged_into_its_legacy_stem_twin_writes(monkeypatch, tmp_path, capsys):
    """[P2] graph.json holds docs/guide.md's page ``docs_guide``. This run
    emits it and a richer cached semantic twin ``guide_doc`` (legacy stem),
    which assembly rekeys to ``docs_guide_doc``, the page's twin; dedup keeps
    the twin. The page survives as the twin; nothing is lost."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    page = _doc(tmp_path, "docs_guide", "guide.md", 1, source="docs/guide.md", node_kind="page",
                _origin="ast")
    twin = _doc(tmp_path, "guide_doc", "guide.md", 1, source="docs/guide.md", **_RICH)
    graph_path = _arm(monkeypatch, tmp_path, nodes=[_saved_at(page, "docs/guide.md"), twin])
    _write_graph(graph_path, [_saved_at(page, "docs/guide.md")], uids=True)
    code = _run()
    err = capsys.readouterr().err
    assert code in (None, 0), err


def test_an_unparseable_graph_is_not_read_as_legacy_and_still_fails_closed(monkeypatch, tmp_path, capsys):
    """The legacy-ID check reads only a parsed graph.json; a corrupt one is
    left to the merge, which refuses to overwrite what it cannot read."""
    graph_path = _arm(monkeypatch, tmp_path, nodes=_notes(tmp_path), extra_argv=["--no-cluster"])
    graph_path.write_text("{not json", encoding="utf-8")
    code = _run()
    err = capsys.readouterr().err
    assert code not in (None, 0)
    assert "Cannot read" in err and "short node ids" not in err, err
    assert graph_path.read_text(encoding="utf-8") == "{not json"
