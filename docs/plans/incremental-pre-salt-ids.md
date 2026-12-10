# Plan: incremental builds that match a full build (pre-salt ids and follow-ups)

## Source material

- Branch `fix/incremental-python-package-import`, commit `c336071d`
  ("WIP (unreviewed): record pre-salt ids and carry a graph marker"). It holds all of
  task 1's code, which has not been reviewed yet.
- Merged PR #1 on this fork (`fdf1d625`): links package imports of unchanged files in
  incremental updates.
- Upstream issue Graphify-Labs/graphify#5975.

Where this plan differs from those sources, this plan wins.

## Decisions already made by the user

Do not reopen these; log a decision only for choices this plan leaves open.

- **Pre-salt ids.** A node whose id is salted records its earlier id in `pre_salt_id`.
  Unsalted nodes carry no such field.
- **The marker.** `graph.json` carries `graph.pre_salt_ids = true` when every AST node in
  it was written by code that records `pre_salt_id`.
  - The marker travels with the data. `extract()` marks its result; `build`, `build_merge`,
    `merge_raw_extraction`, `build_from_json` and the watch reconcile keep it only when every
    AST chunk vouches for its records, and so does every stored AST node that survives into
    the output.
  - Commands do not set it themselves.
  - An unmarked stored graph makes an incremental `update`/`extract` rebuild in full once.
- **Merging graphs.** `merge-driver` and `merge-graphs` always drop the marker.
- **Schema numbers.** `_AST_CACHE_SCHEMA` stays at 66, because the per-file AST cache is
  written before salting. `graph.schema_version` stays at 1, because the README reserves it
  for incompatible format changes.
- **The skill runbook** carries the marker through the skillgen fragments and the
  regenerated host copies. The aider and devin monoliths stay unmarked; the cost is one
  fallback rebuild.
- **Accepted limitation (R1).** A type whose name equals a salted id, such as `A_Swift_Int`
  (whose id is `a_swift_int`), can drop one stub's `pre_salt_id`. Task 4 writes up the real
  fix; do not patch this case in code tonight.
- **Never run the full test suite on Windows.** `test_graph_invariance.py::
  test_line_endings_do_not_change_the_graph` hangs for over 6 minutes there, on `v8` as
  well. Run targeted test files locally; the full suite runs on the PR's CI (Linux).
- **Known noise.** These fail on Windows and are not caused by this work:
  - `test_wheel_packaging`, `test_export_path_length`, `test_hooks`, `test_install` and
    `test_code_only_update_all_hosts[devin|aider]`;
  - the ruff `F821` in `tests/test_export.py:2221`, which is the same on upstream v8;
  - `test_install_roundtrip[user-antigravity]`, which once failed only under parallel
    runs on Linux.
- **Reviews.** Codex is out of credits until 2026-12-11 19:51. Until then use the fallback
  order from the user's CLAUDE.md: a `fable` subagent at high effort, then `copilot`.
  Merging on fallback reviews is allowed.
- **Not tonight.** Do not attempt any of these:
  - running the full suite in WSL, because it writes outside the repository;
  - filing or commenting on GitHub issues, upstream or on the fork;
  - opening PRs against upstream `Graphify-Labs/graphify`.

## Tasks

| # | Task | Depends on | Done-check |
|---|------|------------|------------|
| 1 | Review and land the pre-salt id work | — | The PR from `fix/incremental-python-package-import` into `v8` has green CI and no reproduced review findings left, and is merged |
| 2 | Re-extract the other files using a stub when its users change (R2) | 1 | New tests: for `second-referrer-added` (and the reverse, a second user removed), an incremental `update`, `extract --no-cluster` and `extract` each equal a full build |
| 3 | Fix upstream #5975 on this fork | 1 | A test that reproduces #5975 fails before the fix and passes after; or, if it does not reproduce, a write-up in `docs/reports/issue-5975.md` |
| 4 | Report: a salted-id scheme that cannot collide with ordinary ids (R1) | 1 | `docs/reports/salted-id-scheme.md` exists, with options, costs and one recommendation |

### Task 1: Review and land the pre-salt id work

Work in a worktree of the existing branch, not a new one:
`git worktree add <repo-parent>/graphify_fork.nightshift/pre-salt-ids fix/incremental-python-package-import`.

1. Merge `origin/v8` into the branch first. The branch has two merge bases with `v8`
   (`20b2ac1d` and upstream). After the merge, `git diff origin/v8` must show only this
   work.
2. Run the gates on the touched test files and the five skillgen checks:
   - `tests/test_incremental_python_package_import.py`, `test_incremental_type_stub_ids.py`,
     `test_skill_pre_salt_ids.py`, `test_build.py`, `test_dedup.py`, `test_watch.py`,
     `test_merge_graphs_cli.py`;
   - `python -m tools.skillgen` with `--check`, `--audit-coverage`, `--schema-singleton`,
     `--monolith-roundtrip` and `--always-on-roundtrip`.
3. Run the whole-branch review and the adversarial review against `origin/v8`. Focus on:
   - `vouches_for_pre_salt_ids` and `_unvouched_stored_ids` in `graphify/build.py`;
   - the marker in `_reconcile_existing_graph` (`graphify/watch.py`);
   - the skill fragment edits.
4. Fix only reproduced findings, each with a regression test. Rename the commit subject
   away from "WIP (unreviewed)" with a new commit that states the review outcome; do not
   rewrite the pushed history.
5. Open the PR into `v8` and merge it when clean.

### Task 2: Re-extract the other files using a stub when its users change (R2)

Today: `a.swift` uses `Int`, so the graph stores a bare `int`. Adding `b.swift`, which also
uses `Int`, leaves one shared `int` after an incremental run. A full build instead gives
`a_swift_int` and `b_swift_int`, with each file's edges pointing at its own copy.

- **The fix:** when the changed files add or drop a user of a stub type, re-extract the
  unchanged files that use it as well. Extend `_incremental_partners` in
  `graphify/watch.py`, which already does this for colliding ids, and use it from both the
  watch path and the `graphify extract` path in `graphify/cli.py`.
- **Starting point:** the reproduction scripts are in the coordinator's scratchpad and are
  not available. Rebuild the case as tests in
  `tests/test_incremental_python_package_import.py`, next to the existing
  `test_fallback_records_stub_pre_salt_ids_for_the_next_run`.

### Task 3: Fix upstream #5975 on this fork

The issue: an incremental `graphify extract` exits 1 with "dedup merged N node(s) ...
Refusing to overwrite" when a changed file simply lost a symbol.

1. Read the issue with `gh issue view 5975 -R Graphify-Labs/graphify`.
2. Reproduce it in a test against this fork's `v8`.
3. If it reproduces, fix it test-first and open a PR into this fork's `v8`.
4. If it does not reproduce, write `docs/reports/issue-5975.md` with the exact steps tried,
   and end the task done. Do not comment on the issue.

### Task 4: Report on a salted-id scheme (R1)

Write `docs/reports/salted-id-scheme.md`. No code.

- **The problem:** salted ids such as `a_swift_int` (the path `a.swift` plus `int`) live in
  the same namespace as ordinary ids, so a type named `A_Swift_Int` collides with one.
- **Cover:** at least two schemes, for example a separator `make_id` can never produce, or
  a structured id. For each give:
  - what changes in `_disambiguate_colliding_node_ids` and `_make_id`;
  - that every stored graph needs one full rebuild, and how the marker or a new marker
    would trigger it;
  - the effect on saved queries, exports and the MCP tools that show ids.
- **End with** one recommendation, and say whether it should go upstream.

## Morning steps

1. Open `.nightshift/LOG-2026-12-09.md` (or the newest log) and read *Morning summary*
   and *Needs you* first. Then close the nightshift session and start a fresh one.
2. The Codex stop gate was already off; nothing to turn back on.
3. Review the PRs the night merged. Merge any it left open once you agree with them, in
   dependency order (1, then 2 and 3), retargeting a stacked PR after its base merges.
4. Run the full suite on WSL against the merged `v8`:
   `MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu-26.04 -- bash <scratchpad>/wsl_ci.sh`.
   Ask a fresh session to run it; the script lives in that session's scratchpad.
5. Read `docs/reports/salted-id-scheme.md` and decide on R1.
6. If task 3 produced a fix, decide whether to offer it upstream (a PR or comment on
   #5975).
7. Once Codex has credits again (after 2026-12-11 19:51), optionally run a Codex review of
   the merged work with `gpt-6.2-sol`.
