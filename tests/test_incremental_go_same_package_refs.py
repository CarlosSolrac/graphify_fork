"""Go same-package references must match a full build on an incremental run.

A Go file names its own package's types with no import, and a type's id is
scoped to the package, not the file (`ex_base` for `type Base` in any file of
the package). No import edge ties `b.go`'s `embeds`/`references` edge to the
`a.go` that declares the type, so an incremental run that re-extracted `a.go`
alone kept `b.go` on the bare `base` placeholder after `Base` was declared,
and dropped `b.go`'s edge where a full build keeps the placeholder once `Base`
was gone.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_LLM_ENV_KEYS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "MOONSHOT_API_KEY", "DEEPSEEK_API_KEY", "OLLAMA_BASE_URL",
    "AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID",
)

_COMMANDS = {
    "update": ["update", "."],
    "extract": ["extract", ".", "--code-only", "--no-cluster"],
}


def _run(project: Path, command: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in _LLM_ENV_KEYS}
    env["GRAPHIFY_BACKEND"] = "none"
    result = subprocess.run(
        [sys.executable, "-m", "graphify", *_COMMANDS[command]],
        cwd=project, capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr


def _shape(project: Path, command: str) -> tuple[set[str], set[tuple[str, str, str]]]:
    graph = json.loads((project / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    edges = {
        (edge["source"], edge["target"], edge["relation"])
        for edge in graph.get("links", graph.get("edges", []))
    }
    nodes = {node["id"] for node in graph["nodes"]}
    if command == "extract":
        # A repeated `graphify extract` keeps a sourceless stub nothing references
        # any more (#5726), here the old copy of a deleted or re-salted stub. That
        # is not what these tests are about, so such orphans are left out.
        linked = {end for source, target, _ in edges for end in (source, target)}
        nodes -= {
            node["id"] for node in graph["nodes"]
            if not node.get("source_file") and node["id"] not in linked
        }
    return nodes, edges


def _apply(root: Path, files: "dict[str, str | None]") -> None:
    """Write ``files``; a ``None`` value deletes the file."""
    for rel, text in files.items():
        path = root.joinpath(*rel.split("/"))
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


_GO_MOD = "module ex\n\ngo 1.21\n"
_BASE = "package ex\n\ntype Base struct{}\n\nfunc (Base) Hello() int { return 1 }\n"
_EMBED = "package ex\n\ntype Child struct {\n\tBase\n}\n"
_EMBED_TOO = _EMBED.replace("Child", "Sibling")
_FIELD = "package ex\n\ntype Holder struct {\n\tb Base\n}\n"
_PARAM = "package ex\n\nfunc use(x Base) int { return 1 }\n"
_OTHER = "package ex\n\nfunc f() {}\n"
_HOLDER = "package ex\n\ntype Holder struct{}\n"
_HOLDER_METHOD = "\nfunc (Holder) Base() int { return 2 }\n"
_CALLS_METHOD = "package ex\n\nfunc use(h Holder, x Base) int { return h.Base() }\n"

_CASES: "dict[str, tuple[dict[str, str], dict[str, str | None]]]" = {
    "add-declaring-file-embed": ({"go.mod": _GO_MOD, "b.go": _EMBED}, {"a.go": _BASE}),
    "add-declaring-file-field": ({"go.mod": _GO_MOD, "b.go": _FIELD}, {"a.go": _BASE}),
    "add-declaring-file-param": ({"go.mod": _GO_MOD, "b.go": _PARAM}, {"a.go": _BASE}),
    "add-declaring-file-type-group": (
        {"go.mod": _GO_MOD, "b.go": _EMBED},
        {"a.go": "package ex\n\ntype (\n\tBase struct{}\n\tOther int\n)\n"},
    ),
    # Two users of one undeclared type: their placeholders get path-salted ids.
    "add-declaring-file-two-users": (
        {"go.mod": _GO_MOD, "b.go": _EMBED, "c.go": _EMBED_TOO}, {"a.go": _BASE},
    ),
    "add-in-subpackage": ({"go.mod": _GO_MOD, "p/b.go": _EMBED.replace("package ex", "package p")},
                          {"p/a.go": "package p\n\ntype Base struct{}\n"}),
    "edit-declares-type": ({"go.mod": _GO_MOD, "a.go": _OTHER, "b.go": _EMBED},
                           {"a.go": _OTHER + "\ntype Base struct{}\n"}),
    "delete-declaring-file": ({"go.mod": _GO_MOD, "a.go": _BASE, "b.go": _EMBED}, {"a.go": None}),
    "edit-drops-type": ({"go.mod": _GO_MOD, "a.go": _OTHER + "\ntype Base struct{}\n", "b.go": _FIELD},
                        {"a.go": _OTHER}),
    "edit-drops-type-keeps-commented-copy": (
        {"go.mod": _GO_MOD, "a.go": _OTHER + "\ntype Base struct{}\n", "b.go": _EMBED},
        {"a.go": _OTHER + "\n/*\ntype Base struct{}\n*/\n"},
    ),
    "add-unicode-type": (
        {"go.mod": _GO_MOD, "b.go": "package ex\n\ntype Child struct {\n\t\u00c4rger\n}\n"},
        {"a.go": "package ex\n\ntype \u00c4rger struct{}\n"},
    ),
    # The method does not satisfy the undeclared type `Base`, but the unchanged
    # users call it, and only re-extracting them draws the call edge.
    "edit-adds-method-named-like-a-placeholder": (
        {"go.mod": _GO_MOD, "a.go": _HOLDER, "b.go": _CALLS_METHOD, "c.go": _CALLS_METHOD.replace("use", "use2")},
        {"a.go": _HOLDER + _HOLDER_METHOD},
    ),
    # A method mints its receiver's type even when no scanned file declares it.
    "edit-adds-method-on-an-undeclared-type": (
        {
            "go.mod": _GO_MOD, "a.go": _OTHER,
            "b.go": "package ex\n\nfunc use(h Holder, x Base) {}\n",
            "c.go": "package ex\n\nfunc use2(h Holder, x Base) {}\n",
        },
        {"a.go": _OTHER + _HOLDER_METHOD},
    ),
    "edit-drops-method": (
        {"go.mod": _GO_MOD, "a.go": _HOLDER + _HOLDER_METHOD, "b.go": _CALLS_METHOD},
        {"a.go": _HOLDER},
    ),
    "move-type-between-files": ({"go.mod": _GO_MOD, "a.go": _BASE, "c.go": _OTHER, "b.go": _EMBED},
                                {"a.go": None, "c.go": _OTHER + "\n" + _BASE.split("\n", 2)[2]}),
}


@pytest.mark.parametrize("command", sorted(_COMMANDS))
@pytest.mark.parametrize("case", sorted(_CASES))
def test_go_same_package_refs_match_a_full_build(tmp_path: Path, case: str, command: str) -> None:
    before, change = _CASES[case]

    # Go ids fold in the package directory name, so both trees use one.
    incremental = tmp_path / "incremental" / "ex"
    _apply(incremental, before)
    _run(incremental, command)
    _apply(incremental, change)
    _run(incremental, command)

    full = tmp_path / "full" / "ex"
    _apply(full, {rel: text for rel, text in {**before, **change}.items() if text is not None})
    _run(full, command)

    inc_nodes, inc_edges = _shape(incremental, command)
    full_nodes, full_edges = _shape(full, command)
    assert inc_edges == full_edges, (
        f"only incremental: {sorted(inc_edges - full_edges)}; "
        f"only full build: {sorted(full_edges - inc_edges)}"
    )
    assert inc_nodes == full_nodes


@pytest.mark.parametrize("command", sorted(_COMMANDS))
def test_type_declared_after_its_users_arrive_one_by_one(tmp_path: Path, command: str) -> None:
    steps: "list[dict[str, str | None]]" = [{"go.mod": _GO_MOD, "b.go": _EMBED}, {"c.go": _EMBED_TOO}, {"a.go": _BASE}]

    incremental = tmp_path / "incremental" / "ex"
    full = tmp_path / "full" / "ex"
    for files in steps:
        _apply(incremental, files)
        _run(incremental, command)
        _apply(full, files)
    _run(full, command)

    inc_nodes, inc_edges = _shape(incremental, command)
    full_nodes, full_edges = _shape(full, command)
    assert inc_edges == full_edges, (
        f"only incremental: {sorted(inc_edges - full_edges)}; "
        f"only full build: {sorted(full_edges - inc_edges)}"
    )
    assert inc_nodes == full_nodes


def _partners(tmp_path: Path, files: dict[str, str], stored: dict, targets: list[str],
              deleted: "set[str]" = frozenset()) -> list[str]:
    from graphify.watch import _go_package_partners

    _apply(tmp_path, files)
    code = [tmp_path / rel for rel in files if rel.endswith(".go")]
    found = _go_package_partners(
        [tmp_path / rel for rel in targets],
        {str(tmp_path / rel) for rel in deleted},
        code,
        stored["nodes"],
        stored["links"],
        lambda sf: os.path.abspath(sf) if os.path.isabs(sf) else str(tmp_path / sf),
        set(),
    )
    return sorted(Path(p).relative_to(tmp_path).as_posix() for p in found)


_STORED = {
    "nodes": [
        {"id": "proj_base", "label": "Base", "source_file": "a.go"},
        {"id": "proj_child", "label": "Child", "source_file": "b.go"},
        {"id": "fmt", "label": "fmt", "source_file": ""},
    ],
    "links": [
        {"source": "proj_child", "target": "proj_base", "relation": "embeds",
         "confidence": "EXTRACTED", "source_file": "b.go", "_origin": "ast"},
        {"source": "proj_child", "target": "fmt", "relation": "references",
         "confidence": "EXTRACTED", "source_file": "b.go", "_origin": "ast"},
    ],
}


def test_edit_that_keeps_declarations_widens_nothing(tmp_path: Path) -> None:
    files = {"a.go": _BASE + "// edited\n", "b.go": _EMBED}
    assert _partners(tmp_path, files, _STORED, ["a.go"]) == []


def test_edit_that_drops_a_referenced_type_widens_to_its_referrer(tmp_path: Path) -> None:
    files = {"a.go": _OTHER, "b.go": _EMBED}
    assert _partners(tmp_path, files, _STORED, ["a.go"]) == ["b.go"]


def test_other_directory_and_non_go_files_are_not_widened(tmp_path: Path) -> None:
    files = {"a.go": _OTHER, "q/b.go": _EMBED}
    stored = {
        "nodes": _STORED["nodes"],
        "links": [dict(_STORED["links"][0], source_file="q/b.go")],
    }
    assert _partners(tmp_path, files, stored, ["a.go"]) == []


@pytest.mark.parametrize(("pre_salt_id", "expected"), [
    ("base", ["b.go"]),
    ("other", []),
    # Graph data is untrusted: an unhashable value must not crash the lookup.
    (["base"], []),
    (7, []),
])
def test_salted_placeholder_is_matched_by_its_pre_salt_id(
    tmp_path: Path, pre_salt_id: object, expected: "list[str]",
) -> None:
    stored = {
        "nodes": [
            {"id": "proj_child", "label": "Child", "source_file": "b.go"},
            {"id": "b_go_base", "label": "Base", "source_file": "", "pre_salt_id": pre_salt_id},
        ],
        "links": [dict(_STORED["links"][0], target="b_go_base")],
    }
    files = {"a.go": _BASE, "b.go": _EMBED}
    assert _partners(tmp_path, files, stored, ["a.go"]) == expected


@pytest.mark.parametrize(("source", "expected"), [
    ("type Base struct{}\n\nfunc (b *Base) Hello() int { return 1 }\nfunc F[T any](x T) {}\n",
     {"Base", "Hello", "F"}),
    # Struct fields inside a type group are not declarations.
    ("type (\n\tBase struct {\n\t\tOther int\n\t}\n\tG[T any] struct{}\n\tA = int; B int\n)\n",
     {"Base", "G", "A", "B"}),
    ("type I interface {\n\tM()\n}\n", {"I"}),
    # Comments and literals hide nothing and declare nothing.
    ("/*\ntype Base struct{}\n*/\nfunc f() {}\n", {"f"}),
    ("// type Base int\nvar s = \"\\ntype Str int\"\nvar r = `\ntype Raw int\n`\nfunc f() {}\n", {"f"}),
    ("type \u00c4rger struct{}\nfunc \u00f1() {}\n", {"\u00c4rger", "\u00f1"}),
    ("  type Base struct{}\n\tfunc Run() {}\n", {"Base", "Run"}),
    # A function literal and a type local to a function are not package-level.
    ("var h = func() int { type Local int; return 1 }\n", set()),
])
def test_go_declared_names(tmp_path: Path, source: str, expected: "set[str]") -> None:
    from graphify.watch import _go_declared_names

    path = tmp_path / "a.go"
    path.write_text("package ex\n\n" + source, encoding="utf-8")
    assert _go_declared_names(str(path)) == expected


@pytest.mark.parametrize(("source", "expected"), [
    ("type Base struct{}\n\nfunc (b *Base) Hello() int { return 1 }\nfunc F() {}\n", {"Base", "F"}),
    ("func (Base) Hello() {}\n", {"Base"}),
    ("func (b *Box[K, V]) Hello() {}\n", {"Box"}),
    # Not valid Go: no receiver type to name.
    ("func () Hello() {}\n", set()),
    # Cut off inside the receiver: the name read so far still counts.
    ("func (b *Base", {"Base"}),
])
def test_go_names_a_bare_reference_can_resolve_to(tmp_path: Path, source: str, expected: "set[str]") -> None:
    from graphify.watch import _go_declared_names

    path = tmp_path / "a.go"
    path.write_text("package ex\n\n" + source, encoding="utf-8")
    assert _go_declared_names(str(path), bare=True) == expected


def test_go_selected_names(tmp_path: Path) -> None:
    from graphify.watch import _go_selected_names

    path = tmp_path / "a.go"
    path.write_text("package ex\n\nvar a = h.Base() + h.\n\tNext() // h.No()\nvar s = \"h.Str\"\n", encoding="utf-8")
    assert _go_selected_names(path) == {"Base", "Next"}
    assert _go_selected_names(tmp_path / "gone.go") == set()


def test_file_node_does_not_count_as_a_dropped_declaration(tmp_path: Path) -> None:
    stored = {
        "nodes": [*_STORED["nodes"], {"id": "a", "label": "a.go", "source_file": "a.go"}],
        "links": [{"source": "proj_child", "target": "a", "relation": "references",
                   "confidence": "EXTRACTED", "source_file": "b.go", "_origin": "ast"}],
    }
    files = {"a.go": _BASE + "// edited\n", "b.go": _EMBED}
    assert _partners(tmp_path, files, stored, ["a.go"]) == []


def test_unchanged_importer_in_the_run_is_not_a_changed_file(tmp_path: Path) -> None:
    from graphify.watch import _go_package_partners

    # c.go is re-extracted by another pass but did not change: it must not be
    # read as declaring or dropping anything, nor be widened again.
    files = {"a.go": _BASE + "// edited\n", "b.go": _EMBED, "c.go": _OTHER}
    _apply(tmp_path, files)
    found = _go_package_partners(
        [tmp_path / "a.go"], set(), [tmp_path / rel for rel in files],
        _STORED["nodes"], _STORED["links"],
        lambda sf: os.path.abspath(sf) if os.path.isabs(sf) else str(tmp_path / sf),
        set(), already=[tmp_path / "a.go", tmp_path / "c.go"],
    )
    assert found == []


@pytest.mark.parametrize("placeholder", [
    {"id": "base", "label": "Base", "source_file": ""},
    {"id": "b_go_base", "label": "Base", "source_file": "", "pre_salt_id": "base"},
])
@pytest.mark.parametrize(("declared", "user", "expected"), [
    # A method never satisfies a bare type or function name.
    (_HOLDER + _HOLDER_METHOD, _EMBED, []),
    (_HOLDER + _HOLDER_METHOD, _EMBED + "\n// h.Base()\n", []),
    (_HOLDER + _HOLDER_METHOD + "\ntype Base struct{}\n", _EMBED, ["b.go"]),
    # The user selects the method, so its call may resolve now.
    (_HOLDER + _HOLDER_METHOD, _CALLS_METHOD, ["b.go"]),
])
def test_method_name_matches_a_placeholder_only_when_selected(
    tmp_path: Path, placeholder: "dict[str, str]", declared: str, user: str, expected: "list[str]",
) -> None:
    stored = {
        "nodes": [{"id": "proj_child", "label": "Child", "source_file": "b.go"}, placeholder],
        "links": [dict(_STORED["links"][0], target=placeholder["id"])],
    }
    assert _partners(tmp_path, {"a.go": declared, "b.go": user}, stored, ["a.go"]) == expected


def test_edit_that_drops_a_method_widens_to_its_users(tmp_path: Path) -> None:
    stored = {
        "nodes": [
            {"id": "proj_holder", "label": "Holder", "source_file": "a.go"},
            {"id": "proj_holder_base", "label": ".Base()", "source_file": "a.go"},
        ],
        "links": [{"source": "b_use", "target": "proj_holder_base", "relation": "calls",
                   "confidence": "EXTRACTED", "source_file": "b.go", "_origin": "ast"}],
    }
    files = {"a.go": _HOLDER + _HOLDER_METHOD, "b.go": _CALLS_METHOD}
    assert _partners(tmp_path, files, stored, ["a.go"]) == []
    assert _partners(tmp_path, {**files, "a.go": _HOLDER}, stored, ["a.go"]) == ["b.go"]


def test_method_users_are_found_among_the_package_files_only(tmp_path: Path) -> None:
    # b.go holds two edges to the placeholder; q/c.go is another package.
    edge = dict(_STORED["links"][0], target="base")
    stored = {
        "nodes": [{"id": "base", "label": "Base", "source_file": ""}],
        "links": [edge, dict(edge, relation="references"), dict(edge, source_file="q/c.go")],
    }
    files = {"a.go": _HOLDER + _HOLDER_METHOD, "b.go": _CALLS_METHOD, "q/c.go": _CALLS_METHOD}
    assert _partners(tmp_path, files, stored, ["a.go"]) == ["b.go"]
