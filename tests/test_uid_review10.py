"""Codex round 10 on the stable node uid change (#3774): reproductions.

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

from graphify.build import build, build_from_json, dedup_lost_saved_ids, take_shrink_accounting, upgrade_saved_graph
from tests.test_dedup_shrink_refuses_force_write import _error_line, _run, _stub
from tests.test_node_uids import _explains, _rationale

import graphify.__main__ as mainmod

_RICH = {"description": "d", "summary": "s", "tags": ["t"]}


def _graphify(cwd, *args, env=None):
    return subprocess.run([sys.executable, "-m", "graphify", *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def _concept(nid, label, source, line, **extra):
    return {"id": nid, "label": label, "file_type": "concept", "source_file": source,
            "source_location": f"L{line}", "_origin": "semantic", **extra}


def _extract_in_process(monkeypatch, cwd, target, fresh, *extra_argv):
    """``graphify extract <target>`` from ``cwd`` in process, its semantic
    pass stubbed to return ``fresh``; the exit code."""
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")
    _stub(monkeypatch, fresh)
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", "extract", target, "--backend", "claude", *extra_argv])
    return _run()


def _abs_out_update_graph(tmp_path):
    """``update src`` from ``tmp_path`` with an absolute ``GRAPHIFY_OUT``:
    its graph, as written before uids, with two semantic concepts of
    guide.md an earlier semantic run left (paths as update writes them).
    The env, the graph path and the stubbed semantic records that emit
    both again (dedup merges ``guide_retry_b`` away)."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "guide.md").write_text("# Guide\n\n## Retry\nBounded.\n", encoding="utf-8")
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    shared = tmp_path / "shared-out"
    env = {**os.environ, "GRAPHIFY_OUT": str(shared)}
    r = _graphify(tmp_path, "update", "src", "--no-cluster", env=env)
    assert r.returncode == 0, r.stderr
    graph = shared / "graph.json"
    assert Path((shared / ".graphify_root").read_text(encoding="utf-8")).is_absolute()
    data = json.loads(graph.read_text(encoding="utf-8"))
    assert {n["source_file"] for n in data["nodes"]} == {"src/guide.md", "src/app.py"}
    for node in data["nodes"]:
        node.pop("uid", None)
    data["nodes"].extend([_concept("guide_retry_a", "Retry policy", "src/guide.md", 3),
                          _concept("guide_retry_b", "Retry policy", "src/guide.md", 4)])
    graph.write_text(json.dumps(data), encoding="utf-8")
    guide = (src / "guide.md").as_posix()
    fresh = [_concept("guide_retry_a", "Retry policy", guide, 3, **_RICH),
             _concept("guide_retry_b", "Retry policy", guide, 4)]
    return env, graph, fresh


def _extract_src_into(monkeypatch, tmp_path, graph, fresh):
    import graphify.cli
    monkeypatch.setattr(graphify.cli, "_GRAPHIFY_OUT", str(graph.parent))
    return _extract_in_process(monkeypatch, tmp_path, "src", fresh)


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-u): update with an absolute "
                   "GRAPHIFY_OUT writes an absolute .graphify_root over cwd-relative paths, so extract cannot tell "
                   "which base the saved paths use")
def test_cx10_1_extract_guards_an_update_graph_written_to_an_absolute_out(monkeypatch, tmp_path, capsys):
    """[P1] build.py:2172-2175: "`graphify update src` (relative target,
    run from parent) with an ABSOLUTE `GRAPHIFY_OUT` writes `src/guide.md`
    and an absolute scan-root marker. Then `extract src` upgrading that
    pre-uid graph treats the saved path as scan-relative, so saved and
    fresh nodes get different uids and the shrink guard can miss a dedup
    removal."

    The graph and marker are the real ``update``'s (see
    :func:`_abs_out_update_graph`); ``extract src`` from the parent, into
    the same output, emits both concepts again and dedup merges one away."""
    _, graph, fresh = _abs_out_update_graph(tmp_path)
    before = graph.read_bytes()
    code = _extract_src_into(monkeypatch, tmp_path, graph, fresh)
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "guide_retry_b" in _error_line(err)
    assert graph.read_bytes() == before


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-q): a pre-uid graph stores only "
                   "the collision-salted id, without pre_salt_id, so its upgraded uid differs from a fresh one")
def test_cx10_2_an_upgraded_pre_uid_salted_framework_is_guarded_when_dedup_drops_it(tmp_path):
    """[P1] build.py:2325-2328: "a pre-uid graph can already contain
    collision-salted ids like `app_csproj_framework_net8_0` without a
    `pre_salt_id` field; the upgrade hashes the salted id, a fresh
    extraction hashes `framework_net8_0` (pre_salt_id), so if dedup drops
    that node the guard misses it."

    The real csproj extractor over two projects with one target framework.
    The saved graph is a ``--no-dedup`` build of them as written before
    uids: no ``uid``, no ``pre_salt_id``. The next build dedups."""
    from graphify.extract import extract

    project = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>' \
              '</PropertyGroup></Project>\n'
    for name in ("App.csproj", "Other.csproj"):
        (tmp_path / name).write_text(project, encoding="utf-8")
    paths = [tmp_path / "App.csproj", tmp_path / "Other.csproj"]

    G_saved = build([extract(paths, root=tmp_path)], root=str(tmp_path), dedup=False)
    salted = {nid for nid, d in G_saved.nodes(data=True) if d.get("pre_salt_id")}
    assert "other_csproj_framework_net8_0" in salted, salted
    data = {"nodes": [{**{k: v for k, v in d.items() if k not in ("uid", "pre_salt_id")}, "id": nid}
                      for nid, d in G_saved.nodes(data=True)],
            "links": [{**d, "source": u, "target": v} for u, v, d in G_saved.edges(data=True)]}
    upgrade_saved_graph(data, str(tmp_path))

    G = build([extract(paths, root=tmp_path)], root=str(tmp_path))
    _, _, removed = take_shrink_accounting(G)
    removed_ids = {nid for _, nid in removed}
    assert removed_ids & salted, removed
    new = [(nid, d.get("uid")) for nid, d in G.nodes(data=True)]
    lost = dedup_lost_saved_ids(data["nodes"], new, removed)
    assert sorted(removed_ids & salted) == [i for i in lost if i in salted], (lost, removed)


@pytest.mark.xfail(strict=True, reason="known gap, accepted (decision D-w): in an upgraded pre-uid graph "
                   "a rationale whose target dedup folded keys its uid on the survivor, not the original target")
def test_cx10_3_an_upgraded_rationale_of_a_folded_concept_has_its_fresh_uid(tmp_path):
    """[P2] build.py:1489-1493: "a rationale whose target concept dedup
    folds into another node: fresh uid assignment (before dedup) hashes the
    original target, but the saved `rationale_for` edge points to the
    survivor, so upgrading a pre-uid copy gives the rationale a different
    uid than a fresh build of the same extraction."

    One extraction, built twice: the saved graph is its build with the
    uids stripped (a graph written before uids), then upgraded."""
    (tmp_path / "notes.md").write_text("x\n", encoding="utf-8")
    nodes = [_concept("notes_retry_a", "Retry policy", "notes.md", 1, **_RICH),
             _concept("notes_retry_b", "Retry policy", "notes.md", 2),
             _rationale("notes_rationale_3", "Why: retries are bounded.", 3, source="notes.md")]
    edges = [{**_explains("notes_rationale_3", "notes_retry_b"), "source_file": "notes.md"}]

    def fresh():
        return build([{"nodes": [dict(n) for n in nodes], "edges": [dict(e) for e in edges], "hyperedges": []}],
                     root=str(tmp_path), directed=True)

    G = fresh()
    assert "notes_retry_b" not in G, list(G.nodes)
    assert G.has_edge("notes_rationale_3", "notes_retry_a"), list(G.edges)
    fresh_uid = G.nodes["notes_rationale_3"]["uid"]
    data = {"nodes": [{**{k: v for k, v in d.items() if k != "uid"}, "id": nid} for nid, d in G.nodes(data=True)],
            "links": [{**d, "source": u, "target": v} for u, v, d in G.edges(data=True)]}
    upgrade_saved_graph(data, str(tmp_path))
    upgraded = {n["id"]: n["uid"] for n in data["nodes"]}
    assert upgraded["notes_rationale_3"] == fresh_uid, (upgraded, fresh_uid)


def test_cx10_4_extract_guards_a_graph_an_agent_recipe_built_without_a_root(monkeypatch, tmp_path, capsys):
    """[P2] build.py:2407-2411: "a caller that omits `root` (e.g. an Aider
    build recipe) with absolute `source_file` persists a current-scheme uid
    keyed on the absolute path; a later `extract` of the same corpus hashes
    the scan-relative path, and `upgrade_saved_graph` leaves the existing
    uid untouched because its scheme matches; the guard can miss a removal."

    The saved graph is what skill-aider.md's build step writes:
    ``build_from_json(extraction, directed=...)`` (no root) over a
    subagent's absolute ``source_file``, then ``to_json``. The next
    ``extract`` emits a richer twin of the saved concept, and dedup merges
    the saved one away."""
    from graphify.export import to_json

    corpus = tmp_path / "repo"
    corpus.mkdir()
    (corpus / "README.md").write_text("# Notes\nRetries.\n", encoding="utf-8")
    readme = (corpus / "README.md").as_posix()
    out = corpus / "graphify-out"
    out.mkdir()
    (out / ".graphify_root").write_text(str(corpus.resolve()), encoding="utf-8")
    graph = out / "graph.json"
    G = build_from_json({"nodes": [_concept("readme_retry_b", "Retry policy", readme, 2)], "edges": []},
                        directed=False)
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


def test_cx10_5_an_unchanged_update_persists_uids_into_a_pre_patch_graph(tmp_path):
    """[P2] watch.py:4024-4026: "an unchanged corpus with a valid
    build-state stamp from before this patch (same extractor version)
    exits at the early no-change check before `_reconcile_existing_graph`,
    so the graph never gets uids persisted until a source changes."

    A real ``update``; then its graph as the run before this patch wrote
    it (no uids), its build-state stamp matched to that file as that run
    stamped it. Then ``update`` again, nothing changed."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    out = src / "graphify-out"
    graph = out / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid")
    graph.write_text(json.dumps(data), encoding="utf-8")
    _stamp_as_written(out)

    r = _graphify(tmp_path, "update", "src")
    assert r.returncode == 0, r.stderr
    # The pre-patch stamp no longer vouches (no uid_scheme): the run reconciles.
    assert "No relevant changes" not in r.stdout, r.stdout
    after = json.loads(graph.read_text(encoding="utf-8"))["nodes"]
    missing = [n["id"] for n in after if not n.get("uid")]
    assert not missing, (missing, r.stdout)


def test_cx10_5_an_upgraded_graph_skips_the_next_unchanged_update(tmp_path, capsys):
    """The fix for cx10_5 costs one reconcile, not one per run: once an
    incremental ``update`` persisted the uids, the next unchanged one exits
    early again and leaves the graph as it was."""
    from graphify.watch import _rebuild_code

    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    assert _rebuild_code(src, acquire_lock=False) is True
    out = src / "graphify-out"
    graph = out / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("uid")
    graph.write_text(json.dumps(data), encoding="utf-8")
    _stamp_as_written(out)
    assert _rebuild_code(src, acquire_lock=False, incremental=True) is True
    assert all(n.get("uid") for n in json.loads(graph.read_text(encoding="utf-8"))["nodes"])
    before, mtime_ns = graph.read_bytes(), graph.stat().st_mtime_ns
    capsys.readouterr()

    assert _rebuild_code(src, acquire_lock=False, incremental=True) is True
    assert "none of the 1 scanned files differ" in capsys.readouterr().out
    assert graph.read_bytes() == before
    assert graph.stat().st_mtime_ns == mtime_ns


def test_stamp_vouches_for_uids_only_for_a_current_scheme_stamp_of_the_graph_on_disk(tmp_path):
    """cx10_5: the incremental no-change exit trusts the stamp, not the graph."""
    from graphify.build import UID_SCHEME
    from graphify.watch import _stamp_vouches_for_uids

    graph = tmp_path / "graph.json"
    stamp_path = tmp_path / ".graphify_build_state.json"
    assert _stamp_vouches_for_uids(tmp_path) is False  # no stamp, no graph
    graph.write_text("{}", encoding="utf-8")
    st = graph.stat()
    stamp = {"uid_scheme": UID_SCHEME, "graph_size": st.st_size, "graph_mtime_ns": st.st_mtime_ns}
    for payload, vouches in [("not json", False), ("[]", False),
                             (json.dumps({**stamp, "uid_scheme": None}), False),
                             (json.dumps({**stamp, "graph_size": st.st_size + 1}), False),
                             (json.dumps({**stamp, "graph_mtime_ns": st.st_mtime_ns + 1}), False),
                             (json.dumps(stamp), True)]:
        stamp_path.write_text(payload, encoding="utf-8")
        assert _stamp_vouches_for_uids(tmp_path) is vouches, payload


def _stamp_as_written(out):
    """Match the build-state stamp in ``out`` to its graph.json as it is
    now, as the run that wrote it (before this patch) stamped it."""
    stamp_path = out / ".graphify_build_state.json"
    stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
    stamp.pop("uid_scheme", None)
    st = (out / "graph.json").stat()
    stamp.update(graph_size=st.st_size, graph_mtime_ns=st.st_mtime_ns)
    stamp_path.write_text(json.dumps(stamp), encoding="utf-8")


def test_cx10_5_impact_extract_after_an_unchanged_update_guards_the_dedup_merge(monkeypatch, tmp_path, capsys):
    """cx10_5's practical impact: an ``update`` that persisted uids would
    have keyed the abs-OUT graph's paths from its own base (the cwd), and a
    later ``extract src`` would trust them (checked by hand: with a source
    change before it, the update persists them and this extract refuses).
    The unchanged corpus takes the early exit instead, so the graph stays
    uid-less and the extract misreads it as cx10_1 does."""
    env, graph, fresh = _abs_out_update_graph(tmp_path)
    _stamp_as_written(graph.parent)
    r = _graphify(tmp_path, "update", "src", "--no-cluster", env=env)
    assert r.returncode == 0, r.stderr
    assert "No relevant changes" not in r.stdout, r.stdout
    before = graph.read_bytes()
    code = _extract_src_into(monkeypatch, tmp_path, graph, fresh)
    err = capsys.readouterr().err
    assert code not in (None, 0), err
    assert "guide_retry_b" in _error_line(err)
    assert graph.read_bytes() == before
