"""A graph the skill runbook builds says it records pre-salt ids.

``graphify update`` rebuilds all code once when graph.json lacks the
``pre_salt_ids`` marker. The runbook's Part C merges the AST result into the
extraction Step 4 builds from, and its ``--update`` merge rewrites that
extraction from build_merge's graph, so both have to carry the mark extract()
gives its result; otherwise the first update after every skill run is a full
rebuild.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.skillgen import gen  # noqa: E402

_FALLBACK = "graph.json predates pre-salt id records"
_APP = "def main():\n    return 0\n"


def _artifact(path: str) -> str:
    return next(
        artifact.content for artifact in gen.render_all(gen.load_platforms(), only="claude")
        if artifact.path == path
    )


def _python_blocks(body: str) -> list[str]:
    """The Python source of each ``$(cat graphify-out/.graphify_python) -c "..."`` block."""
    return [
        source.replace('\\"', '"')
        for source in re.findall(r'\.graphify_python\) -c "\n(.*?)\n"\n', body, re.S)
    ]


def _section(body: str, start: str, end: str) -> list[str]:
    return _python_blocks(body.split(start, 1)[1].split(end, 1)[0])


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {
        k: v for k, v in os.environ.items()
        if not k.endswith("_API_KEY") and k not in ("OLLAMA_BASE_URL", "AWS_PROFILE")
    }
    env.update({"GRAPHIFY_BACKEND": "none", "PYTHONPATH": str(REPO_ROOT)})
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result


def _run_blocks(blocks: list[str], cwd: Path) -> None:
    for block in blocks:
        script = block.replace("IS_DIRECTED", "False").replace("IS_FORCE", "False")
        _run([sys.executable, "-c", script], cwd)


def _marked(out: Path) -> bool:
    return json.loads((out / "graph.json").read_text(encoding="utf-8"))["graph"].get("pre_salt_ids") is True


def _skill_build(root: Path) -> tuple[str, Path]:
    """Run the runbook's code-only build of ``app.py``; return the skill and graphify-out."""
    skill = _artifact("graphify/skill.md")
    extraction = [
        *_section(skill, "#### Part A - Structural extraction", "#### Part B - Semantic extraction"),
        *_section(skill, "**Fast path:**", "**MANDATORY"),
        *_section(skill, "#### Part C - Merge AST + semantic", "### Step 4 - Build graph"),
    ]
    assert len(extraction) == 3
    build = _section(skill, "### Step 4 - Build graph", "### Step 4.5")
    manifest = _section(skill, "### Step 9 - Save manifest", "Tell the user")
    assert len(build) == len(manifest) == 1

    app = root / "app.py"
    app.write_text(_APP, encoding="utf-8")
    out = root / "graphify-out"
    out.mkdir()
    # Step 1's outputs: the scan root and the detection result.
    (out / ".graphify_root").write_text(root.as_posix(), encoding="utf-8")
    (out / ".graphify_detect.json").write_text(json.dumps({
        "files": {"code": [str(app)]}, "total_files": 1,
    }), encoding="utf-8")
    _run_blocks([*extraction, *build, *manifest], root)
    return skill, out


def test_skill_build_is_marked_and_the_next_update_stays_incremental(tmp_path: Path) -> None:
    _, out = _skill_build(tmp_path)
    assert _marked(out)

    (tmp_path / "app.py").write_text(f"{_APP}# touched\n", encoding="utf-8")
    stdout = _run([sys.executable, "-m", "graphify", "update", "."], tmp_path).stdout

    assert "Incremental: re-extracting 1 of" in stdout, stdout
    assert _FALLBACK not in stdout, stdout
    assert _marked(out)


def test_skill_update_runbook_keeps_the_marker(tmp_path: Path) -> None:
    skill, out = _skill_build(tmp_path)
    update = _artifact("graphify/skills/claude/references/update.md")
    merge = [block for block in _python_blocks(update) if "from graphify.build import build_merge" in block]
    assert len(merge) == 1

    app = tmp_path / "app.py"
    app.write_text(f"{_APP}\ndef helper():\n    return 1\n", encoding="utf-8")
    (out / ".graphify_detect.json").write_text(json.dumps({
        "files": {"code": [str(app)]}, "total_files": 1,
    }), encoding="utf-8")
    (out / ".graphify_incremental.json").write_text(json.dumps({
        "deleted_files": [], "new_files": {"code": [str(app)]}, "files": {"code": [str(app)]},
    }), encoding="utf-8")
    # The code-only route: Part A on the changed file, the empty semantic
    # result, Part C, the incremental merge, then Step 4 on the merged graph.
    _run_blocks([
        *_section(skill, "#### Part A - Structural extraction", "#### Part B - Semantic extraction"),
        *_section(skill, "**Fast path:**", "**MANDATORY"),
        *_section(skill, "#### Part C - Merge AST + semantic", "### Step 4 - Build graph"),
        *merge,
        *_section(skill, "### Step 4 - Build graph", "### Step 4.5"),
    ], tmp_path)

    graph = json.loads((out / "graph.json").read_text(encoding="utf-8"))
    assert any("helper" in node["id"] for node in graph["nodes"])
    assert _marked(out)

