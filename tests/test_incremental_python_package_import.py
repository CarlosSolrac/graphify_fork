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


def _run(project: Path, command: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in _LLM_ENV_KEYS}
    env["GRAPHIFY_BACKEND"] = "none"
    result = subprocess.run(
        [sys.executable, "-m", "graphify", *_COMMANDS[command]],
        cwd=project, capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr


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
        {key: node[key] for key in ("id", "label", "source_file", "file_type", "type")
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


@pytest.mark.parametrize(("stored_id", "source_file", "package", "expected"), [
    # x.py's naive-salted file id: a full build still holds `x` here.
    ("x_py_x", "x.py", "x_py_x", "nested_src_x_py_x_init"),
    # Its hash-salted form (sha1("x.py")[:6] == "99a930"): likewise not guarded.
    ("x_py_x_99a930", "x.py", "x_py_x_99a930", "nested_src_x_py_x_99a930_init"),
    # Not a salted form of other.py's file id: guarded as stored.
    ("x_py_x", "other.py", "x_py_x", "x_py_x"),
])
def test_repoint_guard_uses_unsalted_context_file_ids(
    tmp_path: Path, stored_id: str, source_file: str, package: str, expected: str
) -> None:
    init = f"nested/src/{package}/__init__.py"
    _write(tmp_path, {source_file: "", init: ""})
    context = [{"id": stored_id, "source_file": source_file}]
    before = [dict(node) for node in context]
    edges = [{"source": "app", "target": package, "relation": "imports", "source_file": "app.py"}]
    _repoint_python_package_imports(
        [tmp_path.joinpath(*init.split("/"))], [], edges, tmp_path, context_nodes=context,
    )
    assert edges[0]["target"] == expected
    assert context == before
