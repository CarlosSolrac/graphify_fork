# Known issues in this fork

Issues that are understood but not fixed. Remove an entry in the pull request that fixes it.
All four were recorded on 2026-12-22, after the merge of upstream 0.9.132 (fork PR #9).
None of them comes from preserving backward compatibility.

| # | Issue | Effect | Also upstream |
|---|---|---|---|
| 1 | [Python: importers re-extracted without need](#1-python-importers-re-extracted-without-need) | Slow update, correct graph | No |
| 2 | [Edges missing after an edit adds a name](#2-edges-missing-after-an-edit-adds-a-name) | Incomplete graph until a full build | Yes |
| 3 | [Flaky memory test](#3-flaky-memory-test) | CI can fail at random | No |
| 4 | [Go: slow when many names are removed from a large graph](#4-go-slow-when-many-names-are-removed-from-a-large-graph) | Slow update, correct graph | Yes |

## 1. Python: importers re-extracted without need

An unchanged `pkg/__init__.py` uses a type that no file defines, for example `Config`. An edit to
any other file that mentions the word `Config`, even in a comment, re-extracts every file that
imports `pkg`. With 30 importers, a one-line comment edit re-extracted 31 extra files.

`_stub_user_partners` adds the initializer to the batch, and `_py_shadowed_importers` then treats it
as edited (both in `graphify/watch.py`).

A fix was tried and dropped, because each version lost correct edges. The last one compared the
labels of the edited file's nodes, and labels do not show that a method moved to another class. A new
attempt needs tests that compare an incremental run with a full build first.

## 2. Edges missing after an edit adds a name

Some edits add a name that unchanged files already refer to, but do not re-extract those files, so
their edges to it are missing until a full build. Known cases:

- Python: `client.py` calls `a.f()`, and an edit adds or moves the method `f` to class `A` in `models.py`.
- Python: a new package `m/__init__.py` replaces the module `m.py` and adds a name that a parent
  package re-exports to `client.py`.

Other cases are handled: for example, declaring a Go type refreshes the files of its package that
already use it.

Workaround: run a full build after an edit like the ones above.

## 3. Flaky memory test

`test_cx4_6_a_long_rationale_chain_keys_in_linear_memory` (`tests/test_uid_review4.py`) requires the
memory peak at 2,000 links to stay under 3 times the peak at 1,000. Run 150 times in one process, it
goes over that limit 7 times.

The extra memory is not graphify's. `_prune_identity` (`graphify/build.py`) parses a path with `pathlib`,
which interns each path part. Now and then that makes Python rebuild its process-wide table of interned
strings, and `tracemalloc` counts the new table. The table's size depends on what else the process has
loaded, not on the chain: 1.8 MiB when the test runs alone, and 7.3 MiB fits the CI failure (9.4 MiB
against a normal 2.0). The chain itself still takes linear memory: 0.9, 2.0 and about 3 MiB.

Workaround: rerun the failed CI job. Likely fix: compare the lowest of several peaks at each length.

## 4. Go: slow when many names are removed from a large graph

`_go_package_partners` (`graphify/watch.py`) rebuilds the set `placeholders | dropped` for every stored
edge. With 400,000 edges, a run that removes 1 name takes about 0.05 s in this step, and one that
removes 2,000 names takes about 4.4 s.

`tests/test_go_partner_speed.py` measures this case. It is marked as a strict expected failure, so it
reports when the issue is fixed. Likely fix: build the set once, before the loop.
