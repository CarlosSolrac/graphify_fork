"""Stable node uids (#3774): ``assign_uids`` gives every node record a uid
that names the same entity across builds, whatever id the build ends with."""
from __future__ import annotations

import hashlib
import random

import pytest

from graphify.build import assign_uids, build


def _uid(*fields, rank=1):
    """The uid of the key of ``fields``, each length-prefixed, and past the
    first its ``rank`` (a heading ancestor is its label and its rank)."""
    key = "".join(f"{len(field)}:{field}" for field in fields) + (f"#{rank}" if rank > 1 else "")
    return "1:" + hashlib.blake2b(key.encode("utf-8"), digest_size=8).hexdigest()


def _assigned(nodes, edges=(), root=None):
    nodes = [dict(n) for n in nodes]
    assign_uids(nodes, [dict(e) for e in edges], root)
    return {str(n["id"]): n["uid"] for n in nodes}


def _code(nid, source="src/a.py", **extra):
    """An AST code symbol (pass ``_origin="semantic"`` for an LLM one)."""
    return {"id": nid, "label": nid, "file_type": "code", "source_file": source, "_origin": "ast",
            **extra}


def _heading(nid, label, line, source="README.md"):
    return {"id": nid, "label": label, "file_type": "document", "node_kind": "heading",
            "source_file": source, "source_location": f"L{line}"}


def _page(nid="readme", source="README.md"):
    return {"id": nid, "label": "README.md", "file_type": "document", "node_kind": "page",
            "source_file": source, "source_location": "L1"}


def _contains(parent, child):
    return {"source": parent, "target": child, "relation": "contains"}


def _rationale(nid, label, line, source="src/a.py"):
    return {"id": nid, "label": label, "file_type": "rationale", "source_file": source,
            "source_location": f"L{line}"}


def _explains(rationale, parent):
    return {"source": rationale, "target": parent, "relation": "rationale_for"}


def test_a_code_symbol_is_its_file_and_its_extractor_id():
    uids = _assigned([_code("a_run"), _code("a_stop", pre_salt_id="a_halt")])
    assert uids["a_run"] == _uid("src/a.py", "code", "a_run")
    assert uids["a_stop"] == _uid("src/a.py", "code", "a_halt")


def test_a_node_with_no_file_is_its_full_id():
    uids = _assigned([{"id": "stub_x", "label": "x", "file_type": "code"},
                      {"id": "stub_y", "label": "x", "file_type": "code", "source_file": ""}])
    assert uids == {"stub_x": _uid("nofile", "stub_x"), "stub_y": _uid("nofile", "stub_y")}


def test_a_shared_module_is_one_entity_across_files():
    """E4: every importing file mints the module; its uid names no file."""
    module = {"id": "foundation", "label": "Foundation", "file_type": "code", "type": "module"}
    nodes = [{**module, "source_file": "a.swift"}, {**module, "source_file": "b.swift"}]
    for node in nodes:
        assign_uids([node], [], None)
    assert nodes[0]["uid"] == nodes[1]["uid"] == _uid("shared", "module", "Foundation")


def test_a_module_label_that_differs_in_case_is_another_entity():
    """E1 (decision logged): Swift module names are case-sensitive, so
    ``foundation`` and ``Foundation`` are two modules that share an id."""
    lower = {"id": "foundation", "label": "foundation", "file_type": "code", "type": "module",
             "source_file": "b.swift"}
    upper = {**lower, "label": "Foundation", "source_file": "a.swift"}
    assign_uids([lower], [], None)
    assign_uids([upper], [], None)
    assert lower["uid"] != upper["uid"]


def test_an_external_concept_is_shared():
    uids = _assigned([{"id": "lodash", "label": "lodash", "file_type": "concept",
                       "type": "external", "external": True, "source_file": ""}])
    assert uids["lodash"] == _uid("shared", "external", "lodash")


def test_a_page_is_its_file():
    """E3: the page and its ``_doc`` twin id name one page."""
    assert _assigned([_page()])["readme"] == _uid("README.md", "page")
    assert _assigned([_page("readme_doc")])["readme_doc"] == _uid("README.md", "page")


def test_a_heading_is_its_path_of_heading_labels():
    nodes = [_page(), _heading("readme_setup", "Setup", 3), _heading("readme_notes", "Notes", 5)]
    edges = [_contains("readme", "readme_setup"), _contains("readme_setup", "readme_notes")]
    uids = _assigned(nodes, edges)
    assert uids["readme_setup"] == _uid("README.md", "heading", "Setup")
    assert uids["readme_notes"] == _uid("README.md", "heading", "Setup", "1", "Notes")


def test_a_heading_survives_a_line_shift_and_a_new_same_text_heading_elsewhere():
    before = _assigned(
        [_page(), _heading("readme_setup", "Setup", 3), _heading("readme_notes", "Notes", 5)],
        [_contains("readme", "readme_setup"), _contains("readme_setup", "readme_notes")],
    )
    # Ten lines added above; a new "Notes" under a new "Usage" heading comes first,
    # so the old "Notes" is now the duplicate the extractor line-suffixes.
    after = _assigned(
        [_page(), _heading("readme_usage", "Usage", 3), _heading("readme_notes", "Notes", 5),
         _heading("readme_setup", "Setup", 13), _heading("readme_notes_15", "Notes", 15)],
        [_contains("readme", "readme_usage"), _contains("readme_usage", "readme_notes"),
         _contains("readme", "readme_setup"), _contains("readme_setup", "readme_notes_15")],
    )
    assert after["readme_setup"] == before["readme_setup"]
    assert after["readme_notes_15"] == before["readme_notes"]
    assert after["readme_notes"] != before["readme_notes"]


def test_a_rationale_is_its_parent_and_its_text_and_survives_a_line_shift():
    def run(line):
        nid = f"a_rationale_{line}"
        return _assigned([_code("a_run"), _rationale(nid, "Retries back off.", line)],
                         [_explains(nid, "a_run")])[nid]

    assert run(4) == run(14) == _uid(
        "src/a.py", "rationale", _uid("src/a.py", "code", "a_run"), "Retries back off.",
    )


def test_a_rationale_whose_parent_is_not_in_the_build_keys_on_the_parent_id():
    uids = _assigned([_rationale("a_rationale_4", "Why.", 4)], [_explains("a_rationale_4", "gone")])
    assert uids["a_rationale_4"] == _uid("src/a.py", "rationale", "id:gone", "Why.")


def test_other_nodes_are_their_file_type_and_id():
    """U2: an LLM concept is keyed by its id: its label is prose that a
    re-extraction may reword, its id the extractor keeps."""
    concept = {"id": "readme_retry", "label": "Retry  Policy!", "file_type": "concept",
               "type": "decision", "source_file": "README.md", "_origin": "semantic"}
    uids = _assigned([concept])
    assert uids["readme_retry"] == _uid("README.md", "concept", "readme_retry")


def test_a_concept_keeps_its_uid_across_a_label_change():
    concept = {"id": "readme_md_retry", "label": "Retry policy for markdown",
               "file_type": "concept", "source_file": "README.md", "_origin": "semantic"}
    assert _assigned([concept]) == _assigned([{**concept, "label": "Retry"}])


def test_two_same_label_concepts_with_different_ids_are_two_entities():
    nodes = [{"id": nid, "label": "Retry", "file_type": "concept", "source_file": "README.md",
              "_origin": "semantic"} for nid in ("readme_retry", "readme_md_retry")]
    uids = _assigned(nodes)
    assert uids["readme_retry"] != uids["readme_md_retry"]


def test_a_legacy_stem_id_and_its_canonical_form_are_one_entity(tmp_path):
    """The key takes the id build_from_json's rekey gives a legacy stem."""
    def concept(nid, source):
        return {"id": nid, "label": "Decisions", "file_type": "document",
                "source_file": source, "_origin": "semantic"}

    legacy = _assigned([concept("guide_b", "docs/guide.md")])
    canonical = _assigned([concept("docs_guide_b", "docs/guide.md")])
    absolute = _assigned([concept("guide_b", str(tmp_path / "docs" / "guide.md"))], root=str(tmp_path))
    dotted = _assigned([concept("guide_b", "docs/../docs/guide.md")])
    assert legacy["guide_b"] == canonical["docs_guide_b"] == absolute["guide_b"] == dotted["guide_b"] == _uid(
        "docs/guide.md", "document", "docs_guide_b",
    )


def test_an_ast_concept_keeps_its_own_id():
    """The rekey skips AST-tier records, which are canonical already."""
    node = {"id": "guide_b", "label": "B", "file_type": "concept", "source_file": "docs/guide.md",
            "_origin": "ast"}
    assert _assigned([node])["guide_b"] == _uid("docs/guide.md", "concept", "guide_b")


def test_two_headings_with_one_path_get_an_ordinal_in_document_order():
    nodes = [_page(), _heading("readme_notes", "Notes", 3), _heading("readme_notes_9", "Notes", 9)]
    edges = [_contains("readme", "readme_notes"), _contains("readme", "readme_notes_9")]
    uids = _assigned(nodes, edges)
    assert uids["readme_notes"] == _uid("README.md", "heading", "Notes")
    assert uids["readme_notes_9"] == _uid("README.md", "heading", "Notes", rank=2)
    # the same records in another order give the same uids
    for seed in range(5):
        shuffled = nodes[:]
        random.Random(seed).shuffle(shuffled)
        assert _assigned(shuffled, edges[::-1]) == uids


def test_two_same_text_rationales_of_one_parent_get_an_ordinal():
    nodes = [_code("a_run"), _rationale("a_rationale_9", "Why.", 9), _rationale("a_rationale_4", "Why.", 4)]
    edges = [_explains("a_rationale_9", "a_run"), _explains("a_rationale_4", "a_run")]
    uids = _assigned(nodes, edges)
    parent = _uid("src/a.py", "code", "a_run")
    assert uids["a_rationale_4"] == _uid("src/a.py", "rationale", parent, "Why.")
    assert uids["a_rationale_9"] == _uid("src/a.py", "rationale", parent, "Why.", rank=2)


def test_twin_records_of_one_id_share_a_uid_without_an_ordinal():
    nodes = [_page(), _heading("readme_notes", "Notes", 3), _heading("readme_notes", "Notes", 3)]
    nodes = [dict(n) for n in nodes]
    assign_uids(nodes, [_contains("readme", "readme_notes")], None)
    assert nodes[1]["uid"] == nodes[2]["uid"] == _uid("README.md", "heading", "Notes")


def test_a_record_that_has_a_uid_keeps_it_and_records_that_name_no_node_are_skipped():
    nodes = [_code("a_run", uid="1:saved"), "not a node", {"id": ["list"]}, {"label": "no id"}]
    assign_uids(nodes, ["not an edge", {"source": None, "target": 2, "relation": "contains"}], None)
    assert nodes[0]["uid"] == "1:saved"
    assert "uid" not in nodes[2] and "uid" not in nodes[3]


def test_a_record_is_read_as_build_reads_it():
    """A numeric id, the legacy ``source`` field and the ``path`` alias."""
    uids = _assigned([
        {"id": 7, "label": "x", "file_type": "code", "source_file": "a.py"},
        {"id": "b_x", "name": "X", "file_type": "concept", "source": "b.md"},
        {"id": "c_x", "label": "X", "file_type": "concept", "path": "c.md"},
    ])
    assert uids["7"] == _uid("a.py", "code", "7")
    assert uids["b_x"] == _uid("b.md", "concept", "b_x")
    assert uids["c_x"] == _uid("c.md", "concept", "c_x")


def test_path_spellings_of_one_file_give_one_uid(tmp_path):
    """N1: ``./x``, an absolute path and ``docs/../x`` are one file."""
    spellings = ["README.md", "./README.md", str(tmp_path / "README.md"), "docs/../README.md",
                 str(tmp_path / "README.md").replace("/", "\\")]
    uids = {
        _assigned([_code("a_run", source=spelled)], root=str(tmp_path))["a_run"]
        for spelled in spellings
    }
    assert uids == {_uid("README.md", "code", "a_run")}


def test_a_file_outside_the_root_is_its_path_relative_to_the_root(tmp_path):
    outside = (tmp_path.parent / "elsewhere.py").as_posix()
    uids = _assigned([_code("a_run", source=outside)], root=str(tmp_path))
    assert uids["a_run"] == _uid("../elsewhere.py", "code", "a_run")


def test_a_file_outside_the_root_has_one_uid_in_every_checkout_folder(tmp_path):
    """A csproj reference ``../Domain/Domain.csproj`` names the same file in
    every checkout, so its uid does not hold the checkout folder."""
    node = {"id": "ext_domain_domain_csproj", "label": "Domain.csproj", "file_type": "code",
            "source_file": "../Domain/Domain.csproj"}
    uids = set()
    for checkout in ("alice_home/proj", "bob_elsewhere/checkout/proj"):
        root = tmp_path / checkout
        root.mkdir(parents=True)
        uids.add(_assigned([node], root=str(root))["ext_domain_domain_csproj"])
    assert len(uids) == 1


def test_a_file_with_no_path_relative_to_the_root_keeps_its_absolute_path(tmp_path, monkeypatch):
    """A file on another drive than the root has no relative form."""
    import os.path

    def no_relative_form(path, start=None):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    outside = (tmp_path.parent / "elsewhere.py").as_posix()
    monkeypatch.setattr(os.path, "relpath", no_relative_form)
    uids = _assigned([_code("a_run", source=outside)], root=str(tmp_path))
    assert uids["a_run"] == _uid(outside, "code", "a_run")


def test_a_symlink_and_its_target_stay_two_files(tmp_path):
    """E5: an in-root symlink is a separate corpus entry."""
    target = tmp_path / "target.md"
    target.write_text("x", encoding="utf-8")
    try:
        (tmp_path / "alias.md").symlink_to(target)
    except OSError:
        pytest.skip("cannot create a symlink here")
    uids = _assigned([_page("alias", "alias.md"), _page("target", "target.md")], root=str(tmp_path))
    assert uids["alias"] == _uid("alias.md", "page")
    assert uids["target"] == _uid("target.md", "page")


def test_two_files_that_mint_one_id_get_their_own_uids():
    """A uid is per record: guide.md and docs/guide.md both mint ``guide_b``."""
    nodes = [{"id": "guide_b", "label": "Decisions", "file_type": "concept", "source_file": "guide.md"},
             {"id": "guide_b", "label": "Setup notes", "file_type": "concept",
              "source_file": "docs/guide.md"}]
    assign_uids(nodes, [], None)
    assert nodes[0]["uid"] == _uid("guide.md", "concept", "guide_b")
    assert nodes[1]["uid"] == _uid("docs/guide.md", "concept", "docs_guide_b")


def test_a_parent_is_looked_up_in_the_childs_own_file():
    """Both files mint ``x_run``; each rationale explains its own file's."""
    nodes = [_code("x_run", source="a.py"), _code("x_run", source="b.py"),
             _rationale("x_rationale_2", "Why.", 2, source="b.py")]
    uids = _assigned(nodes, [_explains("x_rationale_2", "x_run")])
    assert uids["x_rationale_2"] == _uid(
        "b.py", "rationale", _uid("b.py", "code", "x_run"), "Why.",
    )


def test_build_gives_the_renamed_survivor_of_an_id_collision_its_uid(tmp_path):
    """E2: dedup renames guide.rst's ``guide_b`` to ``guide_rst_b``; the uid
    was given before the rename, so it is the one graph.json holds."""
    def concept(label, source):
        return {"id": "guide_b", "label": label, "file_type": "concept",
                "source_file": source, "_origin": "semantic"}

    G = build([{"nodes": [concept("Setup notes", "guide.rst"), concept("Decisions", "guide.md")],
                "edges": [], "hyperedges": []}], root=str(tmp_path))
    rst = [d for _, d in G.nodes(data=True) if d.get("source_file") == "guide.rst"]
    assert [d["uid"] for d in rst] == [_uid("guide.rst", "concept", "guide_b")]
    assert "guide_rst_b" in G


def test_build_carries_the_page_uid_through_the_doc_twin_fold(tmp_path):
    """E3: build_from_json folds the bare page into its ``_doc`` twin; the
    surviving node is still the page."""
    page = {**_page(), "_origin": "ast"}
    twin = {"id": "readme_doc", "label": "Readme notes", "file_type": "document",
            "source_file": "README.md", "_origin": "semantic"}
    G = build([{"nodes": [page, twin], "edges": [], "hyperedges": []}], root=str(tmp_path))
    assert "readme" not in G
    assert G.nodes["readme_doc"]["uid"] == _uid("README.md", "page")


def test_build_from_json_folds_a_graph_without_uids_under_the_pages_uid(tmp_path):
    """build_from_json reloading a graph with no uids gives them (cx2_4), and
    the folded twin is the page."""
    from graphify.build import build_from_json

    twin = {"id": "readme_doc", "label": "Readme notes", "file_type": "document",
            "source_file": "README.md", "_origin": "semantic"}
    G = build_from_json({"nodes": [{**_page(), "_origin": "ast"}, twin], "edges": []}, root=str(tmp_path))
    assert G.nodes["readme_doc"]["uid"] == _uid("README.md", "page")


def test_build_stores_the_uids_dedup_removed_and_the_survivor_keeps_its_own(tmp_path):
    from graphify.build import take_shrink_accounting

    def concept(nid, label, line, **extra):
        return {"id": nid, "label": label, "file_type": "concept", "source_file": "README.md",
                "source_location": f"L{line}", "_origin": "semantic", **extra}

    rich = {"description": "d", "summary": "s", "tags": ["t"]}
    nodes = [concept("readme_retry", "Retry policy", 1, **rich),
             concept("readme_retries", "Retry policy", 2, uid="1:loser")]
    G = build([{"nodes": nodes, "edges": [], "hyperedges": []}], root=str(tmp_path))
    assert list(G.nodes) == ["readme_retry"]
    assert G.nodes["readme_retry"]["uid"] == _uid("README.md", "concept", "readme_retry")
    assert G.graph["_entity_dedup_removed_uids"] == [("1:loser", "readme_retries")]
    assert take_shrink_accounting(G) == (1, 0, [("1:loser", "readme_retries")])
    assert take_shrink_accounting(G) == (0, 0, [])
    assert take_shrink_accounting(object()) == (0, 0, [])


def test_to_json_writes_the_uid_and_not_the_accounting(tmp_path):
    import json

    from graphify.export import to_json

    nodes = [{"id": "readme_retry", "label": "Retry policy", "file_type": "concept",
              "source_file": "README.md", "_origin": "semantic"},
             {"id": "readme_retry_b", "label": "Retry policy", "file_type": "concept",
              "source_file": "README.md", "_origin": "semantic", "uid": "1:twin"}]
    G = build([{"nodes": nodes, "edges": [], "hyperedges": []}], root=str(tmp_path))
    out = tmp_path / "graph.json"
    assert to_json(G, {}, str(out), force=True) is True
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [n["uid"] for n in data["nodes"]] == [_uid("README.md", "concept", "readme_retry")]
    assert "_entity_dedup_removed_uids" not in out.read_text(encoding="utf-8")


def test_merge_graphs_keeps_the_uid(tmp_path, monkeypatch):
    import json
    import sys

    import graphify.__main__ as mainmod

    paths = []
    for repo in ("one", "two"):
        path = tmp_path / repo / "graph.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"nodes": [{"id": "a_run", "label": "run", "file_type": "code",
                                               "source_file": "a.py", "uid": f"1:{repo}"}],
                                    "links": []}), encoding="utf-8")
        paths.append(str(path))
    out = tmp_path / "merged.json"
    monkeypatch.setattr(sys, "argv", ["graphify", "merge-graphs", *paths, "--out", str(out)])
    try:
        mainmod.main()
    except SystemExit as exc:
        assert exc.code in (None, 0)
    uids = sorted(n["uid"] for n in json.loads(out.read_text(encoding="utf-8"))["nodes"])
    assert uids == ["1:one", "1:two"]


def test_a_lost_node_is_counted_per_uid():
    """Two saved nodes of uid U, one left: the one whose id is gone is lost."""
    from graphify.build import dedup_lost_saved_ids

    saved = [{"id": "a", "uid": "1:u"}, {"id": "b", "uid": "1:u"}, {"id": "c", "uid": "1:c"}]
    assert dedup_lost_saved_ids(saved, [("a", "1:u"), ("c", "1:c")], [("1:u", "b")]) == ["b"]
    # both still there, or a fresh duplicate merged away: nothing lost
    assert dedup_lost_saved_ids(
        saved, [("a", "1:u"), ("b", "1:u"), ("c", "1:c")], [("1:u", "b"), ("1:c", "c")],
    ) == []
    assert dedup_lost_saved_ids(saved, [("c", "1:c")], [("1:new", "x")]) == []


def test_a_lost_node_renamed_apart_is_listed_by_saved_order():
    """No saved id of U is gone by id (the survivor was renamed onto one):
    the saved ids beyond the new count are listed, in saved order."""
    from graphify.build import dedup_lost_saved_ids

    saved = [{"id": "b", "uid": "1:u"}, {"id": "a", "uid": "1:u"}]
    assert dedup_lost_saved_ids(saved, [("b", "1:u"), ("a", "1:x")], [("1:u", "a")]) == ["a"]


def test_a_case_only_respelling_of_a_file_is_one_file(tmp_path):
    """N1/abs: on a case-insensitive file system ``readme.MD`` is README.md;
    the relpath takes each component's on-disk spelling."""
    (tmp_path / "Docs").mkdir()
    (tmp_path / "Docs" / "README.md").write_text("x", encoding="utf-8")
    if not (tmp_path / "docs" / "readme.MD").exists():
        pytest.skip("case-sensitive file system: readme.MD is another file")
    spellings = ["Docs/README.md", "docs/readme.MD", str(tmp_path / "DOCS" / "ReadMe.md")]
    uids = {_assigned([_code("a_run", source=spelled)], root=str(tmp_path))["a_run"]
            for spelled in spellings}
    assert uids == {_uid("Docs/README.md", "code", "a_run")}


def test_a_file_that_is_not_on_disk_keeps_its_spelling(tmp_path):
    """A deleted file keeps its lexical spelling from the first missing
    component; the components before it take their on-disk spelling."""
    (tmp_path / "Docs").mkdir()
    # where the file system folds case, spell the existing directory otherwise
    first = "docs" if (tmp_path / "docs").exists() else "Docs"
    uids = _assigned([_code("a_run", source=f"{first}/Gone.md"),
                      _code("b_run", source="Missing/Gone.md")], root=str(tmp_path))
    assert uids["a_run"] == _uid("Docs/Gone.md", "code", "a_run")
    assert uids["b_run"] == _uid("Missing/Gone.md", "code", "b_run")


def test_a_respelled_symlink_stays_its_own_file(tmp_path):
    """E5: the on-disk spelling of a symlink is the link's name, never its
    target's."""
    target = tmp_path / "target.md"
    target.write_text("x", encoding="utf-8")
    try:
        (tmp_path / "alias.md").symlink_to(target)
    except OSError:
        pytest.skip("cannot create a symlink here")
    spelled = "ALIAS.md" if (tmp_path / "ALIAS.md").exists() else "alias.md"
    uids = _assigned([_page("alias", spelled), _page("target", "target.md")], root=str(tmp_path))
    assert uids["alias"] == _uid("alias.md", "page")
    assert uids["target"] == _uid("target.md", "page")


def test_an_unreadable_directory_keeps_the_spelling(tmp_path, monkeypatch):
    (tmp_path / "Docs").mkdir()

    def refuse(path):
        raise PermissionError(path)

    monkeypatch.setattr("graphify.build.os.scandir", refuse)
    uids = _assigned([_code("a_run", source="Docs/a.py")], root=str(tmp_path))
    assert uids["a_run"] == _uid("Docs/a.py", "code", "a_run")


# ── Codex round 1 on the uid change: reproductions (expected outcome asserted) ──


def test_cx1_1_a_minted_import_stub_has_the_shared_uid(tmp_path):
    """[P1] build_from_json mints an external stub for an import target that
    is no node; it must carry the uid an explicit external node gets."""
    nodes = [_code("a_run", source="a.py")]
    edges = [{"source": "a_run", "target": "lodash", "relation": "imports_from",
              "source_file": "a.py"}]
    G = build([{"nodes": nodes, "edges": edges, "hyperedges": []}], root=str(tmp_path))
    assert G.nodes["lodash"].get("uid") == _uid("shared", "external", "lodash")


def test_cx1_1_a_raw_graph_stub_has_the_shared_uid():
    """The --no-cluster path mints its stubs with the same uid."""
    from graphify.build import mint_external_stubs_in_data

    data = {"nodes": [_code("a_run", source="a.py")],
            "links": [{"source": "a_run", "target": "lodash", "relation": "imports_from"}]}
    mint_external_stubs_in_data(data)
    assert data["nodes"][1]["uid"] == _uid("shared", "external", "lodash")


def test_cx1_2_a_heading_ordinal_is_not_a_literal_label_suffix():
    nodes = [_heading("readme_notes", "Notes", 3), _heading("readme_notes_9", "Notes", 9),
             _heading("readme_notes_2", "Notes#2", 12)]
    uids = _assigned(nodes)
    assert len(set(uids.values())) == 3


def test_cx1_6_edge_aliases_and_numeric_endpoints_give_the_ancestry():
    """[P2] assembly folds ``type: contains`` into ``relation`` and numeric
    endpoints into str ids; the heading path must see those parents too."""
    nodes = [_heading("readme_install", "Install", 1), _heading("readme_details", "Details", 2),
             _heading(7, "Usage", 5), _heading(8, "Details", 6)]
    edges = [{"source": "readme_install", "target": "readme_details", "type": "contains"},
             {"source": 7, "target": 8, "relation": "contains"}]
    uids = _assigned(nodes, edges)
    assert uids["readme_details"] == _uid("README.md", "heading", "Install", "1", "Details")
    assert uids["8"] == _uid("README.md", "heading", "Usage", "1", "Details")


def test_cx1_7_a_salted_c_symbol_keeps_its_uid_when_a_header_arrives(tmp_path):
    """[P2] foo.c alone gives its file node the id ``foo``; once foo.h
    exists the extractor salts it to ``foo_c_foo`` without a pre-salt id,
    so the unchanged foo.c node changes uid."""
    from graphify.extract import extract

    def foo_c_uids(corpus):
        result = extract(sorted(corpus.glob("foo.*")), root=corpus, cache_root=corpus, parallel=False)
        nodes = [n for n in result["nodes"] if n.get("source_file") == "foo.c"]
        assign_uids(nodes, result["edges"], str(corpus))
        return {n["label"]: n["uid"] for n in nodes}

    alone, paired = tmp_path / "alone", tmp_path / "paired"
    for corpus in (alone, paired):
        corpus.mkdir()
        (corpus / "foo.c").write_text("int foo(void) { return 1; }\n", encoding="utf-8")
    (paired / "foo.h").write_text("int foo(void);\nint bar(void) { return 2; }\n", encoding="utf-8")
    assert foo_c_uids(alone) == foo_c_uids(paired)


def test_cx1_8_a_missing_id_of_a_shared_uid_is_not_blamed_on_dedup():
    """[P2] dedup removing only a duplicate of the id that survived removes
    nothing saved: build leaves the copy out of the removed records, so the
    guard has no uid to blame (cx3_1 moved this from the guard to build)."""
    from graphify.build import take_shrink_accounting

    copy = {"id": "docs_guide_b", "label": "Decisions", "file_type": "document",
            "source_file": "docs/guide.md", "source_location": "L1", "_origin": "semantic"}
    G = build([{"nodes": [{**copy, "description": "d"}, dict(copy)], "edges": [], "hyperedges": []}])
    collapsed, _, removed = take_shrink_accounting(G)
    assert (collapsed, removed) == (1, [])


# ── Codex round 2 on the uid change: reproductions (expected outcome asserted) ──


def test_cx2_4_build_from_json_alone_gives_every_node_a_uid(tmp_path):
    """[P2] skill-agents.md's workflow calls ``build_from_json`` (with its
    scan root) then ``to_json``, never ``build()``: its nodes must carry
    uids too."""
    from graphify.build import build_from_json

    G = build_from_json({"nodes": [_code("a_run")], "edges": []}, root=str(tmp_path))
    assert [str(uid).startswith("1:") for _, uid in G.nodes(data="uid")] == [True]


def test_build_from_json_without_a_root_gives_no_uid():
    """cx10_4 (D-w): no root names the scan root a uid is keyed from, so
    none is given; one a record carries is kept."""
    from graphify.build import build_from_json

    G = build_from_json({"nodes": [_code("a_run"), _code("a_stop", uid="1:00000000000000aa")], "edges": []})
    assert dict(G.nodes(data="uid")) == {"a_run": None, "a_stop": "1:00000000000000aa"}


def test_build_from_json_without_uids_keeps_the_uids_records_carry_and_gives_none():
    """cluster-only's load: no scan root to key a uid from (D-t)."""
    from graphify.build import build_from_json

    G = build_from_json({"nodes": [_code("a_run"), _code("a_stop", uid="1:00000000000000aa")], "edges": []},
                        uids=False)
    assert dict(G.nodes(data="uid")) == {"a_run": None, "a_stop": "1:00000000000000aa"}


def test_cx2_5_a_semantic_code_record_is_its_canonical_id():
    """[P2] the semantic pass may emit ``file_type: code``; build_from_json
    rekeys the legacy stem ``module_service`` to ``src_module_service``, so
    the two records are one node and must share a uid."""
    from graphify.build import build_from_json

    legacy = _code("module_service", source="src/module.py", label="Service", _origin="semantic")
    canonical = _code("src_module_service", source="src/module.py", label="Service",
                      _origin="semantic")
    assert set(build_from_json({"nodes": [dict(legacy)], "edges": []}).nodes) == {"src_module_service"}
    uids = _assigned([legacy]) | _assigned([canonical])
    assert uids["module_service"] == uids["src_module_service"]


def test_cx2_6_a_heading_added_under_an_earlier_twin_keeps_the_later_childs_uid():
    """[P2] two "Setup" headings; only the second has a "Config" child.
    Adding "Config" under the first must not move the old child's uid."""
    before = [_heading("readme_setup", "Setup", 1), _heading("readme_setup_5", "Setup", 5),
              _heading("readme_config_6", "Config", 6)]
    before_edges = [_contains("readme_setup_5", "readme_config_6")]
    after = [_heading("readme_setup", "Setup", 1), _heading("readme_config_2", "Config", 2),
             _heading("readme_setup_6", "Setup", 6), _heading("readme_config_7", "Config", 7)]
    after_edges = [_contains("readme_setup", "readme_config_2"),
                   _contains("readme_setup_6", "readme_config_7")]
    old = _assigned(before, before_edges)["readme_config_6"]
    new = _assigned(after, after_edges)
    assert new["readme_config_7"] == old
    assert new["readme_config_2"] != old


def test_cx2_7_a_stored_reversed_edge_reads_its_true_direction():
    """[P3] a legacy undirected graph.json stores an arc reversed and keeps
    its direction in ``_src``/``_tgt``; ancestry follows the true arc."""
    reversed_contains = {"source": "readme_config", "target": "readme_setup", "relation": "contains",
                         "_src": "readme_setup", "_tgt": "readme_config"}
    uids = _assigned([_heading("readme_setup", "Setup", 1), _heading("readme_config", "Config", 2)],
                     [reversed_contains])
    assert uids["readme_config"] == _uid("README.md", "heading", "Setup", "1", "Config")
    assert uids["readme_setup"] == _uid("README.md", "heading", "Setup")


# ── Codex round 3 on the uid change: reproductions (expected outcome asserted) ──


def test_cx3_2_a_new_heading_beside_a_saved_one_of_its_key_gets_the_next_ordinal():
    """[P2] graph.json keeps ``readme_notes`` (with its uid); this run adds a
    second "Notes" heading of the same ancestry. The new one must not take
    the saved one's uid."""
    saved = _heading("readme_notes", "Notes", 3)
    assign_uids([saved], [], None)
    nodes = [saved, _heading("readme_notes_9", "Notes", 9)]
    assign_uids(nodes, [], None)
    assert nodes[0]["uid"] == _uid("README.md", "heading", "Notes")
    assert nodes[1]["uid"] == _uid("README.md", "heading", "Notes", rank=2)


def _file_heading(nid, label, line, source):
    return {**_heading(nid, label, line, source=source), "source_file": source}


def test_cx3_5_a_reused_structural_id_reads_its_own_files_edge():
    """[P2] two fragments reuse the heading id ``intro`` and the rationale id
    ``r1`` under different parents; each file's edge decides its own
    ancestry, whatever the fragment order."""
    def run(order):
        files = {
            "a.md": ([_file_heading("setup", "Setup", 1, "a.md"), _file_heading("intro", "Intro", 2, "a.md"),
                      _rationale("r1", "Why", 3, source="a.md")],
                     [{**_contains("setup", "intro"), "source_file": "a.md"},
                      {**_explains("r1", "setup"), "source_file": "a.md"}]),
            "b.md": ([_file_heading("guide", "Guide", 1, "b.md"), _file_heading("intro", "Intro", 2, "b.md"),
                      _rationale("r1", "Why", 3, source="b.md")],
                     [{**_contains("guide", "intro"), "source_file": "b.md"},
                      {**_explains("r1", "guide"), "source_file": "b.md"}]),
        }
        nodes = [n for f in order for n in files[f][0]]
        edges = [e for f in order for e in files[f][1]]
        assign_uids(nodes, edges, None)
        return {(n["source_file"], n["id"]): n["uid"] for n in nodes}

    for order in (("a.md", "b.md"), ("b.md", "a.md")):
        uids = run(order)
        assert uids[("b.md", "intro")] == _uid("b.md", "heading", "Guide", "1", "Intro"), order
        assert uids[("b.md", "r1")] == _uid("b.md", "rationale", _uid("b.md", "heading", "Guide"),
                                            "Why"), order


def test_cx3_6_a_list_valued_heading_label_is_repaired_as_assembly_repairs_it():
    """[P2] a heading whose label is a list (repaired by assembly to its id)
    with a child heading must not raise."""
    parent = {**_heading("readme_setup", "Setup", 1), "label": ["Setup"]}
    uids = _assigned([parent, _heading("readme_config", "Config", 2)],
                     [_contains("readme_setup", "readme_config")])
    assert uids["readme_config"] == _uid("README.md", "heading", "readme_setup", "1", "Config")


def test_cx3_7_a_long_rationale_chain_does_not_recurse():
    """[P3] a chain of 1,000 rationales, each explaining the one before,
    keyed deepest first so no parent key is cached yet."""
    nodes = [_rationale(f"r{i}", f"Why {i}", i + 2) for i in reversed(range(1000))] + [_code("a_run")]
    edges = [_explains("r0", "a_run")] + [_explains(f"r{i}", f"r{i - 1}") for i in range(1, 1000)]
    uids = _assigned(nodes, edges)
    assert len(set(uids.values())) == 1001


def test_a_new_heading_before_a_saved_one_of_its_key_takes_the_next_free_ordinal():
    """The saved "Notes" holds ordinal 1's uid; a new "Notes" above it ranks
    first by line, so it takes the next uid no other id holds."""
    saved = _heading("readme_notes_9", "Notes", 9)
    other = _heading("readme_intro", "Intro", 1)
    assign_uids([saved, other], [], None)
    kept = (saved["uid"], other["uid"])
    nodes = [saved, other, _heading("readme_notes", "Notes", 3)]
    assign_uids(nodes, [], None)
    assert (saved["uid"], other["uid"]) == kept
    assert nodes[2]["uid"] == _uid("README.md", "heading", "Notes", rank=2)


def test_a_rationale_of_a_heading_whose_label_repeats_under_another_parent_keys_on_its_own():
    """cx4_5: ``Notes`` under ``A`` and under ``B`` have two keys, so the
    rationale of the second is no twin of the first: no ordinal."""
    nodes = [_heading("a", "A", 1), _heading("a_notes", "Notes", 2), _heading("b", "B", 3),
             _heading("b_notes", "Notes", 4), _rationale("why", "Why", 5, source="README.md")]
    edges = [_contains("a", "a_notes"), _contains("b", "b_notes"), _explains("why", "b_notes")]
    uids = _assigned(nodes, edges)
    assert uids["why"] == _uid("README.md", "rationale", _uid("README.md", "heading", "B", "1", "Notes"), "Why")


def test_a_record_without_a_usable_id_is_left_out_of_the_parent_ranks():
    """A record whose id is not a string names no node: the rank of the
    heading a rationale explains skips it, and it gets no uid."""
    nodes = [_heading("a_notes", "Notes", 2), {"id": None, "label": "Notes", "file_type": "document",
             "node_kind": "heading", "source_file": "README.md", "source_location": "L3"},
             _rationale("why", "Why", 5, source="README.md")]
    edges = [_explains("why", "a_notes")]
    assign_uids(nodes, edges, None)
    assert "uid" not in nodes[1]
    assert nodes[2]["uid"] == _uid("README.md", "rationale", _uid("README.md", "heading", "Notes"), "Why")


def test_cx4_4_a_second_update_of_a_subfolder_with_an_absolute_out_keeps_its_uids(tmp_path):
    """cx4_4: ``update src`` with an absolute ``GRAPHIFY_OUT`` stores
    ``src/app.py`` relative to the cwd under an absolute marker. A second
    update from the same cwd upgrades the saved graph from its own scan
    root and path base (D-t): a saved node it does not re-extract (a
    semantic concept) gets the uid a fresh build gives it, and the code
    nodes keep theirs. Through the real CLI."""
    import json
    import os
    import subprocess
    import sys

    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    env = {**os.environ, "GRAPHIFY_OUT": str(tmp_path / "shared-out")}

    def update():
        r = subprocess.run([sys.executable, "-m", "graphify", "update", "src", "--no-cluster"], cwd=tmp_path, env=env,
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return {n["id"]: n.get("uid") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"]}

    graph = tmp_path / "shared-out" / "graph.json"
    first = update()
    assert first["app_alpha"] == _uid("app.py", "code", "app_alpha"), first
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert {n["source_file"] for n in data["nodes"]} == {"src/app.py"}
    for node in data["nodes"]:
        node.pop("uid")  # a graph saved before uids
    data["nodes"].append({"id": "app_retry_policy", "label": "Retry policy", "file_type": "concept",
                          "source_file": "src/app.py", "source_location": "L1", "_origin": "semantic"})
    graph.write_text(json.dumps(data), encoding="utf-8")
    (src / "more.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")  # so it writes
    second = update()
    assert second["app_retry_policy"] == _uid("app.py", "concept", "app_retry_policy")
    assert {k: second[k] for k in first} == first


def test_a_rationale_that_explains_itself_keys_on_its_own_id():
    """A ``rationale_for`` self-loop is a cycle: its edge is cut, and the
    rationale keys on the explained id (cx6_3)."""
    uids = _assigned([_rationale("r", "Why.", 2)], [_explains("r", "r")])
    assert uids["r"] == _uid("src/a.py", "rationale", "id:r", "Why.")
