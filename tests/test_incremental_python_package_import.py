"""An incremental run must repoint a package-level import onto the unchanged ``__init__``.

In a uv-workspace / ``src/`` layout (``packages/pkg-b/src/mod_b/__init__.py``) a
Python ``import mod_b`` / ``from mod_b import thing`` targets the dotted id
``mod_b``, and ``_repoint_python_package_imports`` maps that alias onto the real
file node of the package initializer. The alias map was built only from the files
being extracted, so when an update or a repeated ``extract`` re-extracted just the
changed importer, the unchanged ``mod_b/__init__.py`` contributed no alias and the
edge stayed on the bare ``mod_b`` a full build never keeps. Each test compares the
incremental graph with a fresh full build of the same tree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from graphify.extract import _python_context_paths, _repoint_python_package_imports, extract

_LLM_ENV_KEYS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "MOONSHOT_API_KEY", "DEEPSEEK_API_KEY", "OLLAMA_BASE_URL",
    "AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID",
)

_COMMANDS = {
    "update": ["update", "."],
    "extract": ["extract", ".", "--code-only", "--no-cluster"],
}

_WORKSPACE = {
    "packages/pkg-a/src/mod_a/__init__.py": "",
    "packages/pkg-a/src/mod_a/x.py": "def f():\n    return 1\n",
    "packages/pkg-b/src/mod_b/__init__.py": "",
    "packages/pkg-b/src/mod_b/thing.py": "def helper():\n    return 1\n",
}

_IMPORTER = "packages/pkg-a/src/mod_a/x.py"
_IMPORTER_ID = "packages_pkg_a_src_mod_a_x"
_PACKAGE_INIT_ID = "packages_pkg_b_src_mod_b_init"

_IMPORT_LINES = ["import mod_b", "from mod_b import thing"]


def _run(project: Path, command: str) -> str:
    return _run_args(project, *_COMMANDS[command])


def _run_args(project: Path, *args: str) -> str:
    result = _run_result(project, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _run_result(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in _LLM_ENV_KEYS}
    env["GRAPHIFY_BACKEND"] = "none"
    return subprocess.run(
        [sys.executable, "-m", "graphify", *args],
        cwd=project, capture_output=True, text=True, env=env,
    )


def _shape(project: Path) -> tuple[set[str], set[tuple[str, str, str]]]:
    graph = json.loads((project / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    nodes = {node["id"] for node in graph["nodes"]}
    edges = {
        (edge["source"], edge["target"], edge["relation"])
        for edge in graph.get("links", graph.get("edges", []))
    }
    return nodes, edges


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _with_import(files: dict[str, str], import_line: str) -> dict[str, str]:
    return {**files, _IMPORTER: f"{import_line}\n\n{files[_IMPORTER]}"}


def _import_targets(edges, source: str) -> set[str]:
    return {
        target for edge_source, target, relation in edges
        if edge_source == source and relation in ("imports", "imports_from")
    }


@pytest.mark.parametrize("command", sorted(_COMMANDS))
@pytest.mark.parametrize("import_line", _IMPORT_LINES)
def test_incremental_package_import_targets_unchanged_init(
    tmp_path: Path, import_line: str, command: str
) -> None:
    incremental = tmp_path / "incremental"
    _write(incremental, _WORKSPACE)
    _run(incremental, command)
    _write(incremental, _with_import(_WORKSPACE, import_line))
    _run(incremental, command)

    full = tmp_path / "full"
    _write(full, _with_import(_WORKSPACE, import_line))
    _run(full, command)

    inc_nodes, inc_edges = _shape(incremental)
    full_nodes, full_edges = _shape(full)
    assert _PACKAGE_INIT_ID in _import_targets(full_edges, _IMPORTER_ID)
    assert _PACKAGE_INIT_ID in _import_targets(inc_edges, _IMPORTER_ID)
    assert inc_nodes == full_nodes, (
        f"only incremental: {sorted(inc_nodes - full_nodes)}; "
        f"only full build: {sorted(full_nodes - inc_nodes)}"
    )
    assert inc_edges == full_edges, (
        f"only incremental: {sorted(inc_edges - full_edges)}; "
        f"only full build: {sorted(full_edges - inc_edges)}"
    )


def _context_nodes(result: dict, changed: str) -> list[dict]:
    """The unchanged corpus as watch.py hands it to extract()."""
    return [
        {key: node[key] for key in ("id", "label", "source_file", "file_type", "type", "pre_salt_id")
         if key in node}
        for node in result["nodes"]
        if node.get("source_file") and node["source_file"] != changed
    ]


def _incremental_targets(root: Path, files: dict[str, str]) -> tuple[set[str], set[str]]:
    """Import targets of the importer after a full build and after re-extracting it alone."""
    _write(root, files)
    paths = [root.joinpath(*rel.split("/")) for rel in files]
    full = extract(paths, cache_root=root)
    context = _context_nodes(full, _IMPORTER)
    before = [dict(node) for node in context]
    incremental = extract(
        [root.joinpath(*_IMPORTER.split("/"))], cache_root=root,
        resolution_context_nodes=context,
    )
    assert context == before
    assert {node.get("source_file") for node in incremental["nodes"]} <= {_IMPORTER, "", None}

    def targets(result: dict) -> set[str]:
        return {
            edge["target"] for edge in result["edges"]
            if edge["source"] == _IMPORTER_ID and edge["relation"] in ("imports", "imports_from")
        }

    return targets(full), targets(incremental)


@pytest.mark.parametrize("import_line", _IMPORT_LINES)
def test_extract_with_context_repoints_package_import(tmp_path: Path, import_line: str) -> None:
    full, incremental = _incremental_targets(tmp_path, _with_import(_WORKSPACE, import_line))
    assert _PACKAGE_INIT_ID in full
    assert _PACKAGE_INIT_ID in incremental
    assert "mod_b" not in incremental
    assert incremental == full


@pytest.mark.parametrize("import_line", _IMPORT_LINES)
def test_extract_with_context_keeps_existing_node_id(tmp_path: Path, import_line: str) -> None:
    # A top-level `mod_b.py` owns the id `mod_b`: the package alias must not
    # override it, on an incremental run exactly as on a full build.
    files = {**_with_import(_WORKSPACE, import_line), "mod_b.py": "def top():\n    return 1\n"}
    full, incremental = _incremental_targets(tmp_path, files)
    assert "mod_b" in full
    assert _PACKAGE_INIT_ID not in full
    assert incremental == full


def test_python_context_paths_keeps_existing_py_files(tmp_path: Path) -> None:
    _write(tmp_path, {"pkg/rel.py": "", "abs.py": "", "app.ts": ""})
    absolute = tmp_path / "abs.py"
    nodes = [
        {"id": "stub"},
        {"id": "app", "source_file": "app.ts"},
        {"id": "rel", "source_file": "pkg/rel.py"},
        {"id": "abs", "source_file": str(absolute)},
        {"id": "gone", "source_file": "pkg/gone.py"},
    ]
    assert _python_context_paths(nodes, tmp_path) == [tmp_path / "pkg/rel.py", absolute]


_APP = "def main():\n    return 0\n"

_REPOINT_GUARD_CASES = {
    # `pkg.py` and `pkg.ts` both mint the file id `pkg`; a full build salts them
    # apart only after the repoint pass, so the alias for `nested/src/pkg` must
    # stay blocked even though the stored context ids are already salted.
    "salted-context-id": (
        {
            "pkg.py": "def f():\n    return 1\n",
            "pkg.ts": "export const x = 1;\n",
            "nested/src/pkg/__init__.py": "",
        },
        "pkg_py_pkg",
    ),
    # A `.pyt` file mapped to Python by `.graphifyrc` is a second `pkg`
    # initializer: the alias is ambiguous and the import stays on `pkg`.
    "language-override": (
        {
            ".graphifyrc": "language.pyt=python\n",
            "a/src/pkg/__init__.py": "",
            "b/src/pkg/__init__.pyt": "",
        },
        "pkg",
    ),
    # `x.py` and `x.ts` both mint `x`, stored salted as `x_py_x`. A full build
    # still holds the unsalted `x` when it repoints, so the stored `x_py_x` must
    # not block the alias of the touched `nested/src/x_py_x` package.
    "salted-context-id-as-alias": (
        {
            "x.py": "def f():\n    return 1\n",
            "x.ts": "export const y = 1;\n",
            "nested/src/x_py_x/__init__.py": "",
        },
        "nested_src_x_py_x_init",
        "import x_py_x",
        {"nested/src/x_py_x/__init__.py": "# touched\n"},
    ),
}


@pytest.mark.parametrize("case", sorted(_REPOINT_GUARD_CASES))
def test_incremental_package_import_matches_full_build(tmp_path: Path, case: str) -> None:
    files, expected, *rest = _REPOINT_GUARD_CASES[case]
    import_line, touched = rest or ("import pkg", {})
    changed = {
        "app.py": f"{import_line}\n\n{_APP}",
        **{rel: files[rel] + text for rel, text in touched.items()},
    }

    incremental = tmp_path / "incremental"
    _write(incremental, {**files, "app.py": _APP})
    _run(incremental, "update")
    _write(incremental, changed)
    _run(incremental, "update")

    full = tmp_path / "full"
    _write(full, {**files, **changed})
    _run(full, "update")

    _, inc_edges = _shape(incremental)
    _, full_edges = _shape(full)
    assert _import_targets(full_edges, "app") == {expected}
    assert _import_targets(inc_edges, "app") == {expected}


@pytest.mark.parametrize(("pkg_source", "expected"), [
    ("relative", "pkg"),
    ("absolute", "pkg"),
    (None, "nested_src_pkg_init"),
])
def test_repoint_guard_covers_unsalted_context_file_ids(
    tmp_path: Path, pkg_source: str | None, expected: str
) -> None:
    # The stored id of `pkg.py` is salted (`pkg_py_pkg`), but the file still owns
    # the unsalted id `pkg` a full build checks against; files outside the root
    # and nodes without a source_file add nothing.
    _write(tmp_path, {"pkg.py": "", "nested/src/pkg/__init__.py": ""})
    context = [
        {"id": "stub"},
        {"id": "outside", "source_file": str(tmp_path.parent / "outside.py")},
    ]
    if pkg_source is not None:
        source_file = "pkg.py" if pkg_source == "relative" else str(tmp_path / "pkg.py")
        context.append({"id": "pkg_py_pkg", "source_file": source_file})
    before = [dict(node) for node in context]
    edges = [{"source": "app", "target": "pkg", "relation": "imports", "source_file": "app.py"}]
    _repoint_python_package_imports(
        [tmp_path / "nested" / "src" / "pkg" / "__init__.py"], [], edges, tmp_path,
        context_nodes=context,
    )
    assert edges[0]["target"] == expected
    assert context == before


@pytest.mark.parametrize(("context_node", "package", "expected"), [
    # x.py's and x.ts's `f` both mint `x_f`, stored salted as `x_py_x_f`: a full
    # build still holds `x_f` here, so only that id is guarded.
    ({"id": "x_py_x_f", "pre_salt_id": "x_f"}, "x_py_x_f", "nested_src_x_py_x_f_init"),
    ({"id": "x_py_x_f", "pre_salt_id": "x_f"}, "x_f", "x_f"),
    # A hash-salted file id: likewise guarded by its pre-salt id only.
    ({"id": "x_py_x_99a930", "pre_salt_id": "x"}, "x_py_x_99a930", "nested_src_x_py_x_99a930_init"),
    # `def py_x` in x.py: an id that merely looks salted is guarded as stored.
    ({"id": "x_py_x"}, "x_py_x", "x_py_x"),
])
def test_repoint_guard_uses_context_pre_salt_ids(
    tmp_path: Path, context_node: dict[str, str], package: str, expected: str
) -> None:
    init = f"nested/src/{package}/__init__.py"
    _write(tmp_path, {"x.py": "", init: ""})
    context = [{**context_node, "source_file": "x.py"}]
    before = [dict(node) for node in context]
    edges = [{"source": "app", "target": package, "relation": "imports", "source_file": "app.py"}]
    _repoint_python_package_imports(
        [tmp_path.joinpath(*init.split("/"))], [], edges, tmp_path, context_nodes=context,
    )
    assert edges[0]["target"] == expected
    assert context == before


_STUB_FILES = {"nested/src/config/__init__.py": ""}

_STUB_CASES = {
    # `def g(x: Config)` in an unchanged file leaves a sourceless `config` stub,
    # which a full build holds when it repoints: `import config` stays on it.
    "annotation": (
        {"other.py": "def g(x: Config):\n    return x\n", "app.py": _APP},
        {"app.py": f"import config\n\n{_APP}"},
        "config",
    ),
    "base-class": (
        {"other.py": "class A(Config):\n    pass\n", "app.py": _APP},
        {"app.py": f"import config\n\n{_APP}"},
        "config",
    ),
    # Only a comment changes: the import was already blocked by the stub.
    "touch-only": (
        {"other.py": "def g(x: Config):\n    return x\n", "app.py": f"import config\n\n{_APP}"},
        {"app.py": f"import config\n\n{_APP}# touched\n"},
        "config",
    ),
    # Two unchanged files reference `Config`, so the stored stubs are salted
    # (`other_py_config`, `third_py_config`); a full build repoints before
    # salting and still holds the bare `config`.
    "salted": (
        {
            "other.py": "def g(x: Config):\n    return x\n",
            "third.py": "def h(x: Config):\n    return x\n",
            "app.py": _APP,
        },
        {"app.py": f"import config\n\n{_APP}"},
        "config",
    ),
    # The salted stub ids (`other_py_config`) are not ids a full build holds
    # when it repoints, so they must not block the alias of the
    # `nested/src/other_py_config` package.
    "salted-stub-id-as-alias": (
        {
            "nested/src/other_py_config/__init__.py": "",
            "other.py": "def g(x: Config):\n    return x\n",
            "third.py": "def h(x: Config):\n    return x\n",
            "app.py": _APP,
        },
        {"app.py": f"import other_py_config\n\n{_APP}"},
        "nested_src_other_py_config_init",
    ),
    # Control: the only reference to `Config` was in the re-extracted file and
    # is gone, so no stub blocks the alias.
    "removed-reference": (
        {"app.py": f"import config\n\ndef g(x: Config):\n    return x\n"},
        {"app.py": f"import config\n\n{_APP}"},
        "nested_src_config_init",
    ),
}


@pytest.mark.parametrize("command", sorted(_COMMANDS))
@pytest.mark.parametrize("case", sorted(_STUB_CASES))
def test_incremental_import_respects_unchanged_files_stubs(
    tmp_path: Path, case: str, command: str
) -> None:
    before, after, expected = _STUB_CASES[case]

    incremental = tmp_path / "incremental"
    _write(incremental, {**_STUB_FILES, **before})
    _run(incremental, command)
    _write(incremental, after)
    _run(incremental, command)

    full = tmp_path / "full"
    _write(full, {**_STUB_FILES, **before, **after})
    _run(full, command)

    inc_nodes, inc_edges = _shape(incremental)
    full_nodes, full_edges = _shape(full)
    assert _import_targets(full_edges, "app") == {expected}
    assert _import_targets(inc_edges, "app") == {expected}
    assert inc_edges == full_edges
    # `graphify extract` keeps a stub that lost its last reference (`config` in
    # "removed-reference"), a node-only drift that predates this repoint.
    assert inc_nodes - full_nodes <= ({"config"} if command == "extract" else set())
    assert full_nodes <= inc_nodes


@pytest.mark.parametrize(("stub_ids", "expected"), [
    (None, "nested_src_config_init"),
    ({"config"}, "config"),
])
def test_repoint_guard_covers_context_stub_ids(
    tmp_path: Path, stub_ids: set[str] | None, expected: str
) -> None:
    _write(tmp_path, _STUB_FILES)
    edges = [{"source": "app", "target": "config", "relation": "imports", "source_file": "app.py"}]
    _repoint_python_package_imports(
        [tmp_path / "nested" / "src" / "config" / "__init__.py"], [], edges, tmp_path,
        context_stub_ids=stub_ids,
    )
    assert edges[0]["target"] == expected


@pytest.mark.parametrize(("bare_stub_ids", "salted_stub_ids", "expected"), [
    (set(), set(), "nested_src_config_init"),
    # Stored unsalted by an unchanged file.
    ({"config"}, set(), "config"),
    # Stored salted by unchanged files: a full build still holds the bare id.
    (set(), {"config"}, "config"),
])
def test_extract_guards_context_stub_ids(
    tmp_path: Path, bare_stub_ids: set[str], salted_stub_ids: set[str], expected: str
) -> None:
    _write(tmp_path, {**_STUB_FILES, "app.py": f"import config\n\n{_APP}"})
    result = extract(
        [tmp_path / "app.py"], cache_root=tmp_path,
        resolution_context_nodes=[
            {"id": "nested_src_config_init", "label": "__init__.py",
             "source_file": "nested/src/config/__init__.py", "file_type": "code"},
        ],
        resolution_context_bare_stub_ids=bare_stub_ids,
        resolution_context_stub_ids=salted_stub_ids,
    )
    assert {
        edge["target"] for edge in result["edges"]
        if edge["source"] == "app" and edge["relation"] == "imports"
    } == {expected}


def test_context_bare_stub_ids_reads_live_non_import_references(tmp_path: Path) -> None:
    from graphify.watch import _context_bare_stub_ids

    root = tmp_path.resolve()

    def identity(source: str) -> str | None:
        return (root / source).as_posix() if source else None

    nodes = [
        {"id": "other_g", "label": "g()", "source_file": "other.py"},
        {"id": "config", "label": "Config", "source_file": ""},
        {"id": "base", "label": "Base", "source_file": ""},
        {"id": "os", "label": "os", "source_file": ""},
        {"id": "changed_only", "label": "Changed_Only", "source_file": ""},
        {"id": "unreferenced", "label": "Unreferenced", "source_file": ""},
        {"id": None},
    ]
    edges = [
        # A live file's annotation and base-class references keep their stubs.
        {"source": "other_g", "target": "config", "relation": "references",
         "source_file": "other.py"},
        {"source": "base", "target": "other_g", "relation": "inherits",
         "source_file": "other.py"},
        # An import target is not a node yet when a full build repoints.
        {"source": "other", "target": "os", "relation": "imports", "source_file": "other.py"},
        # Referenced only by a re-extracted file, which re-creates it itself.
        {"source": "app_f", "target": "changed_only", "relation": "references",
         "source_file": "app.py"},
        {"source": "x", "target": "config", "relation": "references"},
        {"source": "other_g", "target": ["config"], "relation": "references",
         "source_file": "other.py"},
    ]
    live = {identity("other.py")}

    assert _context_bare_stub_ids(nodes, edges, identity, live) == {"config", "base"}


def test_context_bare_stub_ids_leaves_out_salted_stubs(tmp_path: Path) -> None:
    from graphify.watch import _context_bare_stub_ids

    root = tmp_path.resolve()

    def identity(source: str) -> str | None:
        return (root / source).as_posix() if source else None

    nodes = [
        {"id": "other_g", "label": "g()", "source_file": "other.py"},
        # Salted copies of `config`: `_context_salted_stub_ids` supplies `config`.
        {"id": "other_py_config", "label": "Config", "source_file": "", "pre_salt_id": "config"},
        {"id": "third_py_config", "label": "Config", "source_file": "", "pre_salt_id": "config"},
        # Its id merely starts like other.py's prefix; no pre-salt id: it is bare.
        {"id": "other_py_thing", "label": "Other_Py_Thing", "source_file": ""},
        {"id": "base", "label": "Base", "source_file": ""},
    ]
    edges = [
        {"source": "other_g", "target": "other_py_config", "relation": "references",
         "source_file": "other.py"},
        {"source": "third_h", "target": "third_py_config", "relation": "references",
         "source_file": "third.py"},
        {"source": "other_g", "target": "other_py_thing", "relation": "references",
         "source_file": "other.py"},
        {"source": "base", "target": "other_g", "relation": "inherits",
         "source_file": "other.py"},
    ]
    live = {identity("other.py"), identity("third.py")}

    assert _context_bare_stub_ids(nodes, edges, identity, live) == {
        "other_py_thing", "base",
    }


@pytest.mark.parametrize("command", sorted(_COMMANDS))
@pytest.mark.parametrize("context_fails", [False, True])
def test_extract_cli_passes_bare_stub_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, context_fails: bool, command: str
) -> None:
    # In process, unlike the subprocess runs above, so the CLI's context
    # assembly is measured; an error there drops all context, stub ids too.
    import graphify.__main__ as mainmod
    import graphify.extract as extractmod
    import graphify.watch as watchmod

    for key in _LLM_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GRAPHIFY_BACKEND", "none")
    monkeypatch.delenv("GRAPHIFY_FORCE", raising=False)
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", *_COMMANDS[command]])

    def run() -> None:
        try:
            mainmod.main()
        except SystemExit as exit_info:
            assert exit_info.code in (None, 0)

    _write(tmp_path, {
        **_STUB_FILES, "other.py": "def g(x: Config):\n    return x\n", "app.py": _APP,
    })
    run()

    calls: list[dict] = []
    real_extract = extractmod.extract

    def spy(paths, **kwargs):
        calls.append(kwargs)
        return real_extract(paths, **kwargs)

    def fail(*args, **kwargs):
        raise RuntimeError("unreadable context")

    monkeypatch.setattr(extractmod, "extract", spy)
    if context_fails:
        monkeypatch.setattr(watchmod, "_context_bare_stub_ids", fail)
    _write(tmp_path, {"app.py": f"import config\n\n{_APP}"})
    run()

    assert len(calls) == 1
    if context_fails:
        # extract() leaves out what update passes as None.
        assert calls[0].get("resolution_context_bare_stub_ids") is None
        assert calls[0].get("resolution_context_nodes") is None
    else:
        assert calls[0]["resolution_context_bare_stub_ids"] == {"config"}


def test_salted_nodes_record_their_pre_salt_id(tmp_path: Path) -> None:
    from graphify.extractors.resolution import _disambiguate_colliding_node_ids

    py, ts = str(tmp_path / "x.py"), str(tmp_path / "x.ts")
    nodes = [
        {"id": "x_f", "label": "f()", "source_file": py},
        {"id": "x_f", "label": "f()", "source_file": ts},
        {"id": "x_g", "label": "g()", "source_file": py},
        # Salted again: the first, original id is kept.
        {"id": "x_h", "label": "h()", "source_file": py, "pre_salt_id": "h"},
        {"id": "x_h", "label": "h()", "source_file": ts},
    ]

    _disambiguate_colliding_node_ids(nodes, [], [], tmp_path)

    assert [(n["id"], n.get("pre_salt_id")) for n in nodes] == [
        ("x_py_x_f", "x_f"),
        ("x_ts_x_f", "x_f"),
        ("x_g", None),
        ("x_py_x_h", "h"),
        ("x_ts_x_h", "x_h"),
    ]


_PRE_SALT_CASES = {
    # x.py and x.ts both define `f`, stored salted as `x_py_x_f`. A full build
    # still holds `x_f` when it repoints, so `x_py_x_f` names only the package.
    "salted-id-as-package": (
        {
            "nested/src/x_py_x_f/__init__.py": "",
            "x.py": "def f():\n    return 1\n",
            "x.ts": "export function f() { return 1; }\n",
            "app.py": _APP,
        },
        {"app.py": f"import x_py_x_f\n\n{_APP}"},
        "nested_src_x_py_x_f_init",
    ),
    # `def py_x` in x.py mints `x_py_x` unsalted, shaped like x.py's salted file
    # id: a full build holds it, so the package alias must not shadow it.
    "salted-looking-id-as-package": (
        {
            "nested/src/x_py_x/__init__.py": "",
            "x.py": "def py_x():\n    return 1\n",
            "app.py": _APP,
        },
        {"app.py": f"import x_py_x\n\n{_APP}"},
        "x_py_x",
    ),
}


def _graph(project: Path) -> dict:
    return json.loads((project / "graphify-out" / "graph.json").read_text(encoding="utf-8"))


def _marked(project: Path) -> bool:
    return _graph(project).get("graph", {}).get("pre_salt_ids") is True


def _strip_pre_salt_ids(project: Path) -> None:
    """Turn a fresh graph.json into one written before pre-salt ids were recorded."""
    path = project / "graphify-out" / "graph.json"
    graph = _graph(project)
    assert graph["graph"].pop("pre_salt_ids") is True
    for node in graph["nodes"]:
        node.pop("pre_salt_id", None)
    path.write_text(json.dumps(graph), encoding="utf-8")


@pytest.mark.parametrize("command", sorted(_COMMANDS))
@pytest.mark.parametrize("case", sorted(_PRE_SALT_CASES))
def test_incremental_import_guards_pre_salt_ids(tmp_path: Path, case: str, command: str) -> None:
    before, after, expected = _PRE_SALT_CASES[case]

    incremental = tmp_path / "incremental"
    _write(incremental, before)
    _run(incremental, command)
    _write(incremental, after)
    _run(incremental, command)

    full = tmp_path / "full"
    _write(full, {**before, **after})
    _run(full, command)

    _, inc_edges = _shape(incremental)
    _, full_edges = _shape(full)
    assert _import_targets(full_edges, "app") == {expected}
    assert _import_targets(inc_edges, "app") == {expected}
    assert inc_edges == full_edges


_FALLBACK_MESSAGES = {
    "update": "graph.json predates pre-salt id records; rebuilding the full code graph.",
    "extract": "graph.json predates pre-salt id records; re-extracting all code.",
    "extract-clustered": "graph.json predates pre-salt id records; re-extracting all code.",
}

# The fallback runs `extract` also without --no-cluster, where build_merge puts
# the stored graph's records before the fresh ones into entity dedup.
_FALLBACK_COMMANDS = {**_COMMANDS, "extract-clustered": ["extract", ".", "--code-only"]}

# Two files reference `Int`, so a full build salts its stubs to `a_swift_int`
# and `b_swift_int`, each with pre_salt_id `int`.
_SWIFT_INT_FILES = {
    "a.swift": "func a(x: Int) -> Int { return x }\n",
    "b.swift": "func b(x: Int) -> Int { return x }\n",
}

_OLD_GRAPH_CASES = {
    **{case: (before, after) for case, (before, after, _) in _PRE_SALT_CASES.items()},
    # Nothing is salted and the edit changes no topology: only the marker differs.
    "touch-only": ({"app.py": _APP}, {"app.py": f"{_APP}# touched\n"}),
    # The stored sourceless stubs share their ids with the re-extracted ones.
    "salted-stubs": (
        {**_SWIFT_INT_FILES, "app.py": _APP}, {"app.py": f"{_APP}# touched\n"},
    ),
}


def _sourceless(project: Path) -> set[tuple[str, str | None]]:
    """``(id, pre_salt_id)`` of the graph's nodes without a source file."""
    return {
        (n["id"], n.get("pre_salt_id")) for n in _graph(project)["nodes"]
        if not n.get("source_file")
    }


@pytest.mark.parametrize("command", sorted(_FALLBACK_COMMANDS))
@pytest.mark.parametrize("case", sorted(_OLD_GRAPH_CASES))
def test_graph_without_pre_salt_ids_falls_back_to_full_build(
    tmp_path: Path, case: str, command: str
) -> None:
    before, after = _OLD_GRAPH_CASES[case]
    args = _FALLBACK_COMMANDS[command]

    incremental = tmp_path / "incremental"
    _write(incremental, before)
    _run_args(incremental, *args)
    _strip_pre_salt_ids(incremental)
    _write(incremental, after)
    stdout = _run_args(incremental, *args)

    full = tmp_path / "full"
    _write(full, {**before, **after})
    _run_args(full, *args)

    assert _shape(incremental) == _shape(full)
    # Paired with ids: a merge writes the stored nodes before the fresh ones,
    # so the node order of the two graphs may differ.
    assert sorted((n["id"], n.get("pre_salt_id")) for n in _graph(incremental)["nodes"]) == sorted(
        (n["id"], n.get("pre_salt_id")) for n in _graph(full)["nodes"]
    )
    assert _marked(incremental)
    assert _FALLBACK_MESSAGES[command] in stdout


def test_build_merge_takes_re_emitted_stubs_pre_salt_id_from_the_fresh_record(
    tmp_path: Path,
) -> None:
    from networkx.readwrite import json_graph

    from graphify.build import build_from_json, build_merge

    def stub(nid: str, **extra: str) -> dict:
        return {"id": nid, "label": "Int", "file_type": "code", "_origin": "ast", **extra}

    def fn(nid: str, source: str) -> dict:
        return {"id": nid, "label": nid, "file_type": "code", "_origin": "ast",
                "source_file": source}

    def ref(source: str, target: str, source_file: str) -> dict:
        return {"source": source, "target": target, "relation": "references",
                "confidence": "EXTRACTED", "source_file": source_file}

    stored = build_from_json({
        "nodes": [
            fn("a_a", "a.swift"), fn("b_b", "b.swift"), fn("c_c", "c.swift"),
            # Written before pre-salt ids were recorded; kept attribute: `note`.
            stub("a_swift_int", note="stored"),
            # Stale: the fresh record of this id is not salted.
            stub("b_swift_int", pre_salt_id="int"),
            # Not re-emitted: carried as stored.
            stub("c_swift_int", pre_salt_id="int"),
        ],
        "edges": [ref("a_a", "a_swift_int", "a.swift"), ref("b_b", "b_swift_int", "b.swift"),
                  ref("c_c", "c_swift_int", "c.swift")],
    })
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps(json_graph.node_link_data(stored, edges="links")), encoding="utf-8")

    merged = build_merge([{
        "nodes": [fn("a_a", "a.swift"), fn("b_b", "b.swift"),
                  stub("a_swift_int", pre_salt_id="int"), stub("b_swift_int")],
        "edges": [ref("a_a", "a_swift_int", "a.swift"), ref("b_b", "b_swift_int", "b.swift")],
        "hyperedges": [],
    }], graph_path=graph_path, root=tmp_path)

    assert merged.nodes["a_swift_int"].get("pre_salt_id") == "int"
    assert "pre_salt_id" not in merged.nodes["b_swift_int"]
    assert merged.nodes["c_swift_int"].get("pre_salt_id") == "int"
    # Only pre_salt_id is taken from the fresh record.
    assert merged.nodes["a_swift_int"].get("note") == "stored"


@pytest.mark.parametrize("command", sorted(_FALLBACK_COMMANDS))
def test_fallback_records_stub_pre_salt_ids_for_the_next_run(tmp_path: Path, command: str) -> None:
    # The fallback marks the graph, so the next run trusts that a stored stub
    # without pre_salt_id was never salted. Had the fallback kept the stored
    # `a_swift_int` record without it, a third referrer of `Int` would stay on
    # the bare `int` a full build never holds.
    args = _FALLBACK_COMMANDS[command]
    third = {"c.swift": "func c(x: Int) -> Int { return x }\n"}

    incremental = tmp_path / "incremental"
    _write(incremental, {**_SWIFT_INT_FILES, "app.py": _APP})
    _run_args(incremental, *args)
    _strip_pre_salt_ids(incremental)
    _write(incremental, {"app.py": f"{_APP}# touched\n"})
    assert _FALLBACK_MESSAGES[command] in _run_args(incremental, *args)
    assert _sourceless(incremental) == {("a_swift_int", "int"), ("b_swift_int", "int")}

    _write(incremental, third)
    assert _FALLBACK_MESSAGES[command] not in _run_args(incremental, *args)

    full = tmp_path / "full"
    _write(full, {**_SWIFT_INT_FILES, **third, "app.py": f"{_APP}# touched\n"})
    _run_args(full, *args)

    assert _sourceless(full) == {
        ("a_swift_int", "int"), ("b_swift_int", "int"), ("c_swift_int", "int"),
    }
    assert _sourceless(incremental) == _sourceless(full)
    assert _shape(incremental) == _shape(full)


def test_update_no_cluster_falls_back_and_marks(tmp_path: Path) -> None:
    raw = ("update", ".", "--no-cluster")
    _write(tmp_path, {"app.py": _APP})
    _run_args(tmp_path, *raw)
    _strip_pre_salt_ids(tmp_path)
    _write(tmp_path, {"app.py": f"{_APP}# touched\n"})

    stdout = _run_args(tmp_path, *raw)

    assert _FALLBACK_MESSAGES["update"] in stdout
    assert _marked(tmp_path)


def test_extract_no_cluster_semantic_only_change_keeps_graph_unmarked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only a doc changes: the stored AST nodes are carried as they are, so an
    # unmarked graph neither falls back nor becomes marked.
    import graphify.__main__ as mainmod

    for key in _LLM_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-fake-key")
    monkeypatch.delenv("GRAPHIFY_BACKEND", raising=False)
    monkeypatch.delenv("GRAPHIFY_FORCE", raising=False)
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.chdir(tmp_path)

    calls: list[int] = []

    def semantic(paths, **kwargs):
        # A label per run, so the second write differs from the first.
        calls.append(1)
        chunk = {
            "nodes": [{"id": "readme_topic", "label": f"topic {len(calls)}", "type": "concept",
                       "file_type": "document", "source_file": "README.md"}],
            "edges": [], "hyperedges": [],
        }
        on_chunk = kwargs.get("on_chunk_done")
        if on_chunk:
            on_chunk(0, 1, chunk)
        return {**chunk, "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr("graphify.llm.extract_corpus_parallel", semantic)
    monkeypatch.setattr(mainmod.sys, "argv", [
        "graphify", "extract", str(tmp_path), "--backend", "claude", "--no-cluster",
    ])

    def run() -> None:
        with pytest.raises(SystemExit) as exit_info:
            mainmod.main()
        assert exit_info.value.code in (None, 0)

    _write(tmp_path, {"app.py": _APP, "README.md": "# Title\n\nText\n"})
    run()
    _strip_pre_salt_ids(tmp_path)
    _write(tmp_path, {"README.md": "# Title\n\nMore text\n"})
    before = _graph(tmp_path)
    run()

    after = _graph(tmp_path)
    assert after != before
    assert not _marked(tmp_path)
    assert {n["id"] for n in after["nodes"]} >= {"app", "app_main", "readme_topic"}


@pytest.mark.parametrize("command", sorted(_COMMANDS))
def test_marked_graph_stays_incremental(tmp_path: Path, command: str) -> None:
    _write(tmp_path, {"app.py": _APP})
    _run(tmp_path, command)
    _write(tmp_path, {"app.py": f"{_APP}# touched\n"})
    stdout = _run(tmp_path, command)
    assert _FALLBACK_MESSAGES[command] not in stdout
    assert _marked(tmp_path)


def test_update_on_unreadable_graph_neither_falls_back_nor_overwrites(tmp_path: Path) -> None:
    _write(tmp_path, {"app.py": _APP})
    _run(tmp_path, "update")
    graph_path = tmp_path / "graphify-out" / "graph.json"
    graph_path.write_text("{", encoding="utf-8")
    _write(tmp_path, {"app.py": f"{_APP}# touched\n"})

    result = _run_result(tmp_path, *_COMMANDS["update"])

    assert result.returncode != 0
    assert _FALLBACK_MESSAGES["update"] not in result.stdout
    assert graph_path.read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize("strip", [False, True])
def test_extract_without_ast_pass_keeps_the_stored_marker(tmp_path: Path, strip: bool) -> None:
    # No code changed, so the clustered extract rewrites graph.json from the
    # stored AST nodes: it neither falls back nor vouches for an unmarked graph.
    _write(tmp_path, {"app.py": _APP})
    _run_args(tmp_path, "extract", ".", "--code-only")
    if strip:
        _strip_pre_salt_ids(tmp_path)
    stdout = _run_args(tmp_path, "extract", ".", "--code-only")
    assert "graph.json: " in stdout
    assert _FALLBACK_MESSAGES["extract"] not in stdout
    assert _marked(tmp_path) is not strip


@pytest.mark.parametrize("strip", [False, True])
def test_cluster_only_keeps_the_stored_marker(tmp_path: Path, strip: bool) -> None:
    # Re-clustering rewrites graph.json from the stored nodes without
    # re-extracting them, so the marker is exactly as true as before.
    _write(tmp_path, {"app.py": _APP})
    _run(tmp_path, "update")
    if strip:
        _strip_pre_salt_ids(tmp_path)
    _run_args(tmp_path, "cluster-only", ".")
    assert _marked(tmp_path) is not strip


@pytest.mark.parametrize(("current_marked", "other_marked"), [
    (True, True), (True, False), (False, True),
])
def test_merge_driver_never_marks_the_union(
    tmp_path: Path, current_marked: bool, other_marked: bool
) -> None:
    # A union of two graphs is no build: each side salted only its own
    # collisions, so the union's records vouch for neither. The next update
    # falls back once and marks the rebuilt graph.
    graphs = {}
    for name, marked, source in (("current", current_marked, "a.py"), ("other", other_marked, "b.py")):
        project = tmp_path / name
        _write(project, {source: _APP})
        _run(project, "update")
        if not marked:
            _strip_pre_salt_ids(project)
        graphs[name] = project / "graphify-out" / "graph.json"
    base = tmp_path / "base.json"
    base.write_text(graphs["current"].read_text(encoding="utf-8"), encoding="utf-8")

    _run_args(tmp_path, "merge-driver", str(base), str(graphs["current"]), str(graphs["other"]))

    assert not _marked(tmp_path / "current")


def test_merge_graphs_output_is_not_marked(tmp_path: Path) -> None:
    # Repo-prefixed ids are no build's ids, so no pre-salt id describes them.
    inputs = []
    for name in ("one", "two"):
        _write(tmp_path / name, {"app.py": _APP})
        _run(tmp_path / name, "update")
        assert _marked(tmp_path / name)
        inputs.append(str(tmp_path / name / "graphify-out" / "graph.json"))
    merged = tmp_path / "merged.json"

    _run_args(tmp_path, "merge-graphs", *inputs, "--out", str(merged))

    assert "pre_salt_ids" not in json.loads(merged.read_text(encoding="utf-8")).get("graph", {})


# The marker travels with the data: an extraction or graph is marked iff its
# graph-level metadata says so (export.records_pre_salt_ids).


def _ast_fn(nid: str, source_file: str) -> dict:
    return {"id": nid, "label": f"{nid}()", "file_type": "code", "_origin": "ast",
            "source_file": source_file, "source_location": "L1"}


def _ast_stub(nid: str) -> dict:
    return {"id": nid, "label": nid, "file_type": "code", "_origin": "ast"}


def _semantic(nid: str, source_file: str) -> dict:
    return {"id": nid, "label": nid, "file_type": "document", "_origin": "semantic",
            "source_file": source_file}


def _ref(source: str, target: str, source_file: str) -> dict:
    return {"source": source, "target": target, "relation": "references",
            "confidence": "EXTRACTED", "source_file": source_file, "_origin": "ast"}


def _chunk(nodes: list[dict], edges: list[dict] | None = None, *, marked: bool) -> dict:
    chunk: dict = {"nodes": nodes, "edges": edges or [], "hyperedges": []}
    if marked:
        chunk["graph"] = {"pre_salt_ids": True}
    return chunk


def test_extract_marks_its_result(tmp_path: Path) -> None:
    from graphify.export import records_pre_salt_ids

    _write(tmp_path, {"app.py": _APP})

    result = extract([tmp_path / "app.py"], cache_root=tmp_path)

    assert records_pre_salt_ids(result.get("graph"))


@pytest.mark.parametrize("marked", [False, True])
def test_build_from_json_copies_the_marker(marked: bool) -> None:
    from graphify.build import build_from_json
    from graphify.export import records_pre_salt_ids

    graph = build_from_json(_chunk([_ast_fn("app_main", "app.py")], marked=marked))

    assert records_pre_salt_ids(graph.graph) is marked


_BUILD_CASES = {
    # A semantic chunk holds no node the AST pass salted.
    "marked-ast-and-unmarked-semantic": ([True, False], True),
    "unmarked-ast": ([True, None], False),
    "only-unmarked-semantic": ([False], True),
    "no-chunks": ([], True),
}


@pytest.mark.parametrize("case", sorted(_BUILD_CASES))
def test_build_marks_only_when_every_ast_chunk_is_marked(case: str) -> None:
    from graphify.build import build
    from graphify.export import records_pre_salt_ids

    kinds, expected = _BUILD_CASES[case]
    # True: marked AST chunk; None: unmarked AST chunk; False: unmarked semantic chunk.
    chunks = [
        _chunk([_semantic(f"doc{i}", "README.md")], marked=False) if kind is False
        else _chunk([_ast_fn(f"f{i}", f"m{i}.py")], marked=bool(kind))
        for i, kind in enumerate(kinds)
    ]

    assert records_pre_salt_ids(build(chunks).graph) is expected


# (stored nodes, stored edges, stored marked, new chunk, marked after
# build_merge, marked after merge_raw_extraction)
_MERGE_CASES: dict[str, tuple[list[dict], list[dict], bool, dict, bool, bool]] = {
    "marked-stored-marked-new": (
        [_ast_fn("app_main", "app.py"), _ast_fn("lib_f", "lib.py")], [], True,
        _chunk([_ast_fn("app_main", "app.py")], marked=True), True, True,
    ),
    "marked-stored-unmarked-new": (
        [_ast_fn("app_main", "app.py")], [], True,
        _chunk([_ast_fn("app_main", "app.py")], marked=False), False, False,
    ),
    # Only a doc changed: the stored graph alone decides.
    "marked-stored-semantic-new": (
        [_ast_fn("app_main", "app.py")], [], True,
        _chunk([_semantic("readme", "README.md")], marked=False), True, True,
    ),
    "unmarked-stored-semantic-new": (
        [_ast_fn("app_main", "app.py")], [], False,
        _chunk([_semantic("readme", "README.md")], marked=False), False, False,
    ),
    # Every stored AST node is replaced by the fresh record of its file.
    "unmarked-stored-all-replaced": (
        [_ast_fn("app_main", "app.py"), _semantic("readme", "README.md")], [], False,
        _chunk([_ast_fn("app_main", "app.py")], marked=True), True, True,
    ),
    # An unchanged file's node keeps the record an older writer left.
    "unmarked-stored-carried-ast": (
        [_ast_fn("app_main", "app.py"), _ast_fn("lib_f", "lib.py")], [], False,
        _chunk([_ast_fn("app_main", "app.py")], marked=True), False, False,
    ),
    # A stub the fresh pass re-emits takes its pre_salt_id from the fresh record.
    "unmarked-stored-re-emitted-stub": (
        [_ast_fn("app_main", "app.py"), _ast_stub("int")], [_ref("app_main", "int", "app.py")], False,
        _chunk([_ast_fn("app_main", "app.py"), _ast_stub("int")], [_ref("app_main", "int", "app.py")],
               marked=True),
        True, True,
    ),
    # A stub the fresh pass no longer emits: build_merge sweeps it as an
    # orphan, the raw merge carries it.
    "unmarked-stored-dropped-stub": (
        [_ast_fn("app_main", "app.py"), _ast_stub("int")], [_ref("app_main", "int", "app.py")], False,
        _chunk([_ast_fn("app_main", "app.py")], marked=True), True, False,
    ),
}


@pytest.mark.parametrize("merge", ["build_merge", "merge_raw_extraction"])
@pytest.mark.parametrize("case", sorted(_MERGE_CASES))
def test_merge_marks_only_when_stored_and_fresh_records_hold(
    tmp_path: Path, case: str, merge: str,
) -> None:
    from graphify.build import build_merge, merge_raw_extraction
    from graphify.export import records_pre_salt_ids

    nodes, edges, stored_marked, new, after_build_merge, after_raw = _MERGE_CASES[case]
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps({
        "graph": {"pre_salt_ids": True} if stored_marked else {},
        "nodes": nodes, "links": edges, "hyperedges": [],
    }), encoding="utf-8")

    if merge == "build_merge":
        marked = records_pre_salt_ids(build_merge([new], graph_path=graph_path, root=tmp_path).graph)
        assert marked is after_build_merge
    else:
        marked = records_pre_salt_ids(merge_raw_extraction(new, graph_path, root=tmp_path).get("graph"))
        assert marked is after_raw


@pytest.mark.parametrize("marked", [False, True])
def test_merge_without_stored_graph_follows_the_fresh_chunks(tmp_path: Path, marked: bool) -> None:
    from graphify.build import build_merge, merge_raw_extraction
    from graphify.export import records_pre_salt_ids

    new = _chunk([_ast_fn("app_main", "app.py")], marked=marked)
    graph_path = tmp_path / "graph.json"

    assert records_pre_salt_ids(build_merge([new], graph_path=graph_path, root=tmp_path).graph) is marked
    assert records_pre_salt_ids(merge_raw_extraction(new, graph_path, root=tmp_path).get("graph")) is marked


# (stored marked, fresh result, full rebuild, marked after reconcile)
_RECONCILE_CASES: dict[str, tuple[bool, dict, bool, bool]] = {
    "marked-stored-marked-fresh": (
        True, _chunk([_ast_fn("app_main", "app.py")], marked=True), False, True,
    ),
    "marked-stored-unmarked-fresh": (
        True, _chunk([_ast_fn("app_main", "app.py")], marked=False), False, False,
    ),
    # Nothing re-extracted: the stand-in result holds no AST node.
    "marked-stored-no-fresh-ast": (True, _chunk([], marked=False), False, True),
    # lib.py is not re-extracted, so its stored node is preserved as written.
    "unmarked-stored-preserved-ast": (
        False, _chunk([_ast_fn("app_main", "app.py")], marked=True), False, False,
    ),
    "unmarked-stored-full-rebuild": (
        False,
        _chunk([_ast_fn("app_main", "app.py"), _ast_fn("lib_f", "lib.py")], marked=True), True, True,
    ),
}


@pytest.mark.parametrize("case", sorted(_RECONCILE_CASES))
def test_reconcile_marks_only_when_stored_and_fresh_records_hold(tmp_path: Path, case: str) -> None:
    from graphify.export import records_pre_salt_ids
    from graphify.watch import _reconcile_existing_graph

    stored_marked, fresh, full_rebuild, expected = _RECONCILE_CASES[case]
    _write(tmp_path, {"app.py": _APP, "lib.py": "def f():\n    return 1\n"})
    code_files = [tmp_path / "app.py", tmp_path / "lib.py"]
    out = tmp_path / "graphify-out"
    out.mkdir()
    (out / ".graphify_root").write_text(str(tmp_path), encoding="utf-8")
    graph = out / "graph.json"
    graph.write_text(json.dumps({
        "graph": {"pre_salt_ids": True} if stored_marked else {},
        "nodes": [_ast_fn("app_main", "app.py"), _ast_fn("lib_f", "lib.py")],
        "links": [], "hyperedges": [],
    }), encoding="utf-8")
    targets = code_files if full_rebuild else [tmp_path / "app.py"] if fresh["nodes"] else []

    result, _ = _reconcile_existing_graph(
        graph, fresh, out=out, project_root=tmp_path, watch_root=tmp_path,
        code_files=code_files, extract_targets=targets, full_rebuild=full_rebuild,
        deleted_paths=set(), deleted_source_identities=set(),
    )

    assert records_pre_salt_ids(result.get("graph")) is expected
