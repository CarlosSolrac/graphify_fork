# Known issues in this fork

Issues that are understood but not fixed. Remove an entry in the pull request that fixes it, and keep
the numbers of the others: code refers to them. All were recorded on 2026-12-22, after the merge of
upstream 0.9.132 (fork PR #9).
None of them comes from preserving backward compatibility.

| # | Issue | Effect | Also upstream |
|---|---|---|---|
| 1 | [Python: importers re-extracted without need](#1-python-importers-re-extracted-without-need) | Slow update, correct graph | No |
| 2 | [Edges missing after an edit adds a name](#2-edges-missing-after-an-edit-adds-a-name) | Incomplete graph until a full build | Yes |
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

## 4. Go: slow when many names are removed from a large graph

`_go_package_partners` (`graphify/watch.py`) rebuilds the set `placeholders | dropped` for every stored
edge. With 400,000 edges, a run that removes 1 name takes about 0.05 s in this step, and one that
removes 2,000 names takes about 4.4 s.

`tests/test_go_partner_speed.py` measures this case. It is marked as a strict expected failure, so it
reports when the issue is fixed. Likely fix: build the set once, before the loop.
