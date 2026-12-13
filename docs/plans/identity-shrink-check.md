# Identity-based dedup shrink check

Design mode, size **Standard**: three layers in one process (dedup's merge
map, build's id translation, the `graphify extract` write guard). No external
system beyond the saved `graph.json`, so there is no context view.

Status: **revision 2, decided 2026-12-13** after a second opinion (Fable),
with the user's delegation. Nothing here is implemented. Revision 1 proposed a
new entity key computed before dedup; it is superseded because its losses and
the saved graph were in different id spaces, and because the codebase already
has a saved-id comparison to reuse (ADR-0001).

Covers upstream issue #5975, fork decision D9, and Codex finding F1 of
2026-12-13. The spec lives in `docs/plans/` because this fork keeps its plans
there.

## Problem

`graphify extract` refuses to write when dedup "collapsed" nodes and the node
count falls (#3774, `graphify/cli.py:6359-6385`). Both halves count nodes:

1. **The count of merges is wrong both ways on the fork.** Fork PR #4 subtracts
   same-id compression credited per group *before* dedup
   (`graphify/build.py:2765-2786`). A group dedup keeps apart (a shared-type
   pair renamed `a_setup` / `b_setup`) still cancels a real merge elsewhere.
   Reproduced: a lost `decisions_record` plus that pair gives `collapsed=0`;
   upstream gives 1.
2. **The shrink test compares counts.** It refuses when `collapsed > 0` and
   `new_n < existing_n - pruned`. A symbol that a changed file legitimately
   lost lowers `new_n` just as a merge does. That is #5975: upstream refuses a
   correct write.

The guard exists to answer one question: *did dedup merge away a node the
saved graph holds?* `to_json` already answers a version of it, by id, for
semantic nodes (`graphify/export.py:475-503`, using
`_lost_saved_semantic_nodes` at `graphify/build.py:180-261`). `extract` skips
that check on a complete run, because it calls `to_json(force=True)`
(`graphify/cli.py:6361`, `6395`).

## 1. Size and numbers

| Quantity | Value | Source |
|---|---|---|
| Nodes per graph | 10^3 to 10^5 typical | *inferred*; no stated limit |
| Extra work per extract | one set of saved ids and one dict lookup per saved id | this design |
| Memory | the saved node list is already parsed by `existing_graph_node_count` (`graphify/export.py:333`); one extra `set[str]` of ids, ~10 MB at 10^5 | arithmetic, ~100 B per id *inferred* |

Streaming for 10^6-node graphs is out of scope (ADR-0004); NFR-04 measures.

## 2. Context view

Skipped: one external store (`graph.json`), below the two-system threshold.

## 3. Container view

Skipped: one process.

## 4. State diagram

The states of one **saved id** during an `extract` run. Ids are compared after
the translation `to_json` already applies: legacy-stem rewrite and doc-twin
fold (`_renamed_present`, `graphify/build.py:189-192`).

```mermaid
stateDiagram-v2
    [*] --> Saved: id in the saved graph.json
    Saved --> Present: id, or its translation, is in the new graph
    Saved --> Merged: dedup_remap maps it to a survivor in the new graph
    Saved --> Gone: absent, and not in dedup_remap
    Present --> [*]
    Merged --> Refused: unless --allow-dedup-shrink
    Merged --> Written: --allow-dedup-shrink
    Gone --> Written: extraction removed it (deleted file or symbol)
    Refused --> [*]
    Written --> [*]
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-01-4-state-diagram) <!-- design-spec:viewer -->

`Gone` is #5975: `build_merge` removes a re-extracted file's stored records
before `build` runs (`graphify/build.py:3308-3315`, `3560-3579`), so a symbol
the file no longer emits never reaches dedup and never enters `dedup_remap`.

## 5. Component flowchart

```mermaid
flowchart LR
    subgraph Core
        Dedup["deduplicate_entities: record every merged-away id and its survivor"]
    end
    subgraph Build
        Translate["saved_id_present: decide whether a saved id survives under a translated id"]
    end
    subgraph Guard
        Verdict["dedup_merged_saved_ids: decide which saved ids dedup merged away"]
    end
    subgraph Orchestration
        Extract["graphify extract: write, or exit 1 naming up to 20 merged ids"]
    end
    Dedup -- "dedup_remap: dict[str, str]" --> Verdict
    Translate -- "bool per id" --> Verdict
    Verdict -- "MergedSavedIds" --> Extract
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-02-5-component-flowchart) <!-- design-spec:viewer -->

- `deduplicate_entities` is unchanged; `remap_out` already exists (#4940).
- `saved_id_present` is `_renamed_present` lifted out of
  `_lost_saved_semantic_nodes` so both guards share one translation.
- `dedup_merged_saved_ids` replaces the count test at
  `graphify/cli.py:6363-6373`, and fork PR #4's accounting at
  `graphify/build.py:2765-2786` is removed with it.

## 6. Boundary contracts

| boundary | input | output | grain/key | invariants | owner |
|---|---|---|---|---|---|
| dedup → guard | records | `dedup_remap: dict[str, str]` (existing `G.graph["_dedup_remap"]`) | one entry per merged-away id | key ≠ value; ids are post-rename, as dedup emits them | `dedup.py` |
| `saved_id_present` | saved id, new graph ids, translation maps | `bool` | one call per saved id | true iff the id or its stem/doc-twin translation is a new graph id; same rule as `to_json` | `build.py` |
| `dedup_merged_saved_ids` | saved node list, new graph ids, `dedup_remap` | `MergedSavedIds(ids: tuple[str, ...])`, frozen, sorted | one id per saved node dedup merged away | an id is listed iff it is saved, not present, and maps through `dedup_remap` to a present survivor; AST and semantic tiers alike | `build.py` |
| guard → CLI | `MergedSavedIds`, flags | exit 1 with ids, or write | one verdict per run | refuse iff `ids` is non-empty, dedup ran, the run is complete, and `--allow-dedup-shrink` is off | `cli.py` |

Import direction: `cli` → `build` → `dedup`, and `cli` → `export`; unchanged.
`take_shrink_accounting` keeps returning `_pruned_node_count` for `to_json`'s
non-forced path; this guard no longer reads either counter.

## 7. Dependency matrix

Not applicable: four existing modules; direction unchanged.

## 8. Model lineage

Not applicable: no SQL models. Data flows dedup → translation → verdict.

## 9. Directory tree

```text
graphify/
  build.py   # saved_id_present (lifted), MergedSavedIds, dedup_merged_saved_ids; PR #4 accounting removed
  cli.py     # the #3774 block calls dedup_merged_saved_ids
tests/
  test_dedup_shrink_refuses_force_write.py   # #5975, F1, rename-then-merge cases
```

## 10. Decisions

### ADR-0001: Compare saved ids in the final graph's id space
- Status: Accepted (2026-12-13)
- Context: revision 1 keyed losses on ids from before dedup. Dedup renames
  colliding ids before it merges (`graphify/dedup.py:1195-1199`) and
  `build_from_json` rewrites ids after it (`graphify/build.py:1973-1977`), so
  those keys can miss the saved graph's ids.
- Decision: start from the saved ids, translate them the way `to_json` does,
  and ask whether dedup merged each one away.
- Alternatives: an entity key before dedup plus a `renames_out` from dedup
  (revision 1; two id spaces, a second mechanism); fix the per-group credit in
  the count (still a count).
- Consequences: one translation shared by both guards; dedup is untouched.

### ADR-0002: Refuse on merged saved ids, not on node-count shrink
- Status: Accepted (2026-12-13)
- Context: a count falls for legitimate deletions too (#5975).
- Decision: refuse iff `MergedSavedIds` is non-empty. Print up to 20 ids and
  the total.
- Alternatives: keep the count with corrected accounting (still refuses
  #5975 when a deletion and a merge coincide).
- Consequences: #5975 and F1 close together.

### ADR-0003: A same-id record replaced by another file is not refused here
- Status: Accepted (2026-12-13)
- Context: when a fresh `y@a.md` replaces a saved `y@b.md`, the id survives
  and only provenance changes. Upstream warns (`graphify/dedup.py:1236-1237`).
- Decision: out of this guard; the id is `Present`. A refusal for provenance
  replacement would be new behaviour and goes in its own change if wanted.
- Alternatives: refuse (revision 1's `Dropped` state).
- Consequences: D9 resolves as: refused iff dedup merges a saved id away.

### ADR-0004: No streaming for 10^6-node graphs
- Status: Accepted (2026-12-13)
- Context: the CLI already parses the whole saved graph.
- Decision: hold the saved ids as a set.
- Alternatives: stream the saved nodes.
- Consequences: revisit only if a real graph that size appears.

### ADR-0005: Build on `upstream/v8`, then merge into the fork
- Status: Accepted (2026-12-13)
- Context: upstream has no `_compression_key`; the fork does (PR #4).
- Decision: implement on a branch from `upstream/v8`; merging it into the
  fork explicitly removes PR #4's accounting. Offer the same branch upstream
  as the #5975 fix.
- Alternatives: implement on the fork and backport (two versions to review).
- Consequences: the fork merge has a planned conflict in `build.py`.

## 11. NFRs

| ID | Requirement | Target | Verified by |
|----|-------------|--------|-------------|
| NFR-01 | No refusal when a changed file lost a symbol | 0 refusals | `test_incremental_extract_writes_when_a_changed_file_lost_a_symbol` (fails on upstream today) |
| NFR-02 | Refusal when dedup merges a saved id, with a renamed shared-type pair present | refusal | new test (F1) |
| NFR-03 | Refusal names the merged ids | ≤ 20 ids plus total in stderr | new test |
| NFR-04 | Extra peak memory | < 20 MB at 10^5 nodes | one `tracemalloc` run on a generated graph |

## 15. Change impact

```mermaid
flowchart LR
    DedupPy["graphify/dedup.py"]
    BuildPy["graphify/build.py"]:::changed
    ExportPy["graphify/export.py"]
    CliPy["graphify/cli.py"]:::changed
    ShrinkTests["tests/test_dedup_shrink_refuses_force_write.py"]:::changed
    DedupPy -- "dedup_remap" --> BuildPy
    BuildPy -- "MergedSavedIds" --> CliPy
    ExportPy -- "saved node list" --> CliPy
    classDef changed fill:#fff8c5,stroke:#9a6700
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-03-15-change-impact) <!-- design-spec:viewer -->

## Out of scope

- Merges outside dedup that run after it: the doc-twin merge
  (`graphify/build.py:1997-2011`) and the ghost merge
  (`graphify/build.py:2221-2228`). Today's counter ignores them too.
- The `--no-cluster` write path, which writes the merged raw graph with no
  dedup guard (`graphify/cli.py:6188-6196`).
- `watch`/`update`, which use their own `_check_shrink`.

## Known limitation

A saved id `x` that is renamed by a collision new this run (to `b_x`) and then
merged (into `a_x`) is not in `dedup_remap` under `x`, so it is `Gone`, not
`Merged`. Closing it needs dedup to report renames; left for a follow-up with
a test, if it shows up in practice.
