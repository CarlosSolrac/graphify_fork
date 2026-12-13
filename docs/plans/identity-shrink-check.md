# Identity-based dedup shrink check

Design mode, size **Standard**: three layers in one process (dedup core, build
accounting, the `graphify extract` write guard). No external system beyond the
saved `graph.json`, so there is no context view. Status: **draft, awaiting
approval**. Nothing here is implemented.

Covers upstream issue #5975, fork decision D9, and Codex finding F1 of
2026-12-13. The spec lives in `docs/plans/` because this fork keeps its plans
there; it is not `docs/design.md`, which describes nothing here.

## Problem

`graphify extract` refuses to write when dedup "collapsed" nodes and the graph
shrinks (#3774). Both halves of that test count nodes, not entities:

1. **The count of losses is wrong both ways.** `build()` counts
   `records before dedup - records after - same-id compression`
   (`graphify/build.py:2765-2786`). The compression term is credited per
   `_compression_key` group *before* dedup, so a group dedup actually keeps
   apart (a shared-type pair renamed `a_setup` / `b_setup`) still cancels a real
   fold elsewhere. Reproduced: one lost `decisions_record` plus that pair gives
   `collapsed=0` (upstream gives 1; the fork's PR #4 introduced this).
2. **The shrink test compares counts.** `graphify/cli.py:6363-6373` refuses when
   `collapsed > 0` and `new_n < existing_n - pruned`. A symbol a changed file
   legitimately lost lowers `new_n` just as a dedup loss does, so the guard
   cannot tell them apart. That is #5975: upstream refuses a correct write.
   The fork's PR #4 suppressed the false positive by not counting same-id
   compression, which is the change F1 exploits and D9 questions.

Neither half asks the question the guard exists for: *did dedup remove an
entity the saved graph holds?*

## 1. Size and numbers

| Quantity | Value | Source |
|---|---|---|
| Nodes per graph | 10^3 to 10^5 typical; 10^6 at the extreme | *inferred*: no stated limit; open question 1 |
| Extra work per extract | one set of entity keys before dedup, one after, one from the saved graph | this design |
| Memory | ~3 sets × n keys × ~100 B ≈ 30 MB at 10^5 nodes, 300 MB at 10^6 | arithmetic, 100 B per tuple of two short strings *inferred* |
| Time | O(n) set operations; dominated by the `graph.json` parse the CLI already does in `existing_graph_node_count` (`graphify/export.py:333`) | code |

The 10^6 case is the only one where the extra sets matter; open question 1 asks
whether it is real.

## 2. Context view

Skipped: one external store (`graph.json`), below the two-system threshold.

## 3. Container view

Skipped: one process.

## 4. State diagram

One **entity** is one `(id, source key)` pair as `_compression_key` defines it
(`graphify/build.py:2688`): `(id, source_file)`, or `(id, type, label)` for the
shared types `module` and `namespace` (`graphify/dedup.py:667`). Each record
entering dedup reaches exactly one end state.

```mermaid
stateDiagram-v2
    [*] --> Emitted: extraction or stored graph supplies a record
    Emitted --> Kept: survives under its own id
    Emitted --> Compressed: another record of the same entity survives
    Emitted --> Renamed: collision rename gives it a qualified id
    Emitted --> Folded: merged into a different entity (remap_out)
    Emitted --> Dropped: same id, other file, no rename recorded
    Kept --> [*]
    Compressed --> [*]
    Renamed --> [*]
    Folded --> Lost
    Dropped --> Lost
    Lost --> [*]
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-01-4-state-diagram) <!-- design-spec:viewer -->

`Compressed` and `Renamed` keep the entity. `Folded` and `Dropped` lose it. The
`Dropped` path is real: two `concept` records with id `y` from `a.md` and `b.md`
leave one `y` and an empty `remap_out` (reproduced 2026-12-13). So `remap_out`
alone cannot be the account.

## 5. Component flowchart

```mermaid
flowchart LR
    subgraph Core
        Dedup["deduplicate_entities: choose survivors; report every fold and rename"]
        Keys["entity_key: decide when two records are one entity"]
    end
    subgraph Accounting
        Account["account_dedup: decide which entities dedup lost"]
    end
    subgraph Guard
        Saved[["load_saved_entities: read the saved graph's entity keys"]]
        Check["dedup_shrink_verdict: refuse iff a saved entity was lost to dedup"]
    end
    subgraph Orchestration
        Extract["graphify extract: write, or exit 1 with the lost entities"]
    end
    Keys -- "EntityKey" --> Account
    Dedup -- "DedupReport" --> Account
    Account -- "DedupLosses" --> Check
    Saved -- "frozenset[EntityKey]" --> Check
    Check -- "ShrinkVerdict" --> Extract
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-02-5-component-flowchart) <!-- design-spec:viewer -->

- `entity_key` is today's `_compression_key`, renamed for what it decides.
- `deduplicate_entities` already fills `remap_out` for folds (#4940). It gains a
  `renames_out` for the collision renames it already computes in
  `_extension_qualified_id` and `_path_qualify_dropped_collisions`
  (`graphify/dedup.py:769`, `graphify/dedup.py:907`).
- `account_dedup` replaces the subtraction at `graphify/build.py:2785-2786`.
- `dedup_shrink_verdict` replaces the count comparison at
  `graphify/cli.py:6363-6373`.

## 6. Boundary contracts

| boundary | input | output | grain/key | invariants | owner |
|---|---|---|---|---|---|
| `entity_key` | one node record | `EntityKey` (frozen tuple type) | one key per record | equal keys iff the records are one entity; shared types ignore `source_file` | `build.py` |
| `deduplicate_entities` → `account_dedup` | records before dedup | `DedupReport(survivors, folds, renames)`, frozen | one entry per record removed or renamed, keyed by `(id, source key)` | every record before dedup is a survivor, compressed into one, folded, renamed, or absent from all three (dropped) | `dedup.py` |
| `account_dedup` → guard | `DedupReport`, keys before | `DedupLosses(lost: frozenset[EntityKey])`, frozen | one key per lost entity | `lost` = keys before − keys that survive under their own or a renamed id; a fold target's key is not lost | `build.py` |
| `load_saved_entities` | `graph.json` path | `frozenset[EntityKey]`, `None` (no file), or `MALFORMED_GRAPH` | one key per saved node | same `None`/malformed rules as `existing_graph_node_count` | `export.py` |
| `dedup_shrink_verdict` | `DedupLosses`, saved keys, flags | `ShrinkVerdict = Write \| Refuse(lost_saved)` | one verdict per run | refuses iff `--allow-dedup-shrink` is off and `lost ∩ saved ≠ ∅`; a symbol removed by extraction is never in `lost`, because it never reached dedup | `cli.py` |

`G.graph["_dedup_collapsed"]` (an int) becomes `G.graph["_dedup_lost"]` (the
`DedupLosses`), still popped by `take_shrink_accounting` and `to_json`, so
`graph.json` does not change. Import direction: `cli` → `build` → `dedup`, and
`cli` → `export`; unchanged.

## 7. Dependency matrix

Not applicable: four modules, all existing (`dedup`, `build`, `export`, `cli`),
and the direction above does not change.

## 8. Model lineage

Not applicable: no SQL models. Data flows records → dedup → accounting →
verdict, as the flowchart shows.

## 9. Directory tree

```text
graphify/
  dedup.py      # + renames_out on deduplicate_entities
  build.py      # entity_key, DedupLosses, account_dedup; take_shrink_accounting returns DedupLosses
  export.py     # + load_saved_entities beside existing_graph_node_count
  cli.py        # dedup_shrink_verdict replaces the count test
tests/
  test_dedup_shrink_refuses_force_write.py   # F1, D9 and #5975 cases, as entity sets
```

## 10. Decisions

### ADR-0001: Account dedup losses by entity, not by record count
- Status: Proposed
- Date: 2026-12-13
- Context: the record count cannot tell compression from a fold once a group
  dedup keeps apart is present (F1), and same-id drops across files leave no
  trace in `remap_out`.
- Decision: compare the entity keys before dedup with those that survive under
  their own or a renamed id. Dedup reports its renames.
- Alternatives: count `len(remap_out)` only (misses the `Dropped` path);
  keep the subtraction and fix the per-group credit (still a count, still
  defeated by any rename we do not model).
- Consequences: `deduplicate_entities` gains one output; the key definition
  lives in one function shared by the accounting and dedup.

### ADR-0002: Refuse on saved entities lost to dedup, not on node-count shrink
- Status: Proposed
- Date: 2026-12-13
- Context: a node count falls for legitimate deletions too, which is #5975.
- Decision: refuse iff an entity in the saved graph is in `DedupLosses.lost`.
  Print the lost ids.
- Alternatives: keep the count test with the corrected accounting (still
  refuses #5975 when a deletion and a real fold coincide); refuse on any loss,
  saved or not (refuses first runs that #3774 never meant to block).
- Consequences: #5975 closes; the refusal names what would be lost. A fold of
  two entities that both first appear in this run is written without a
  refusal, as today.

### ADR-0003: D9 follows from ADR-0002
- Status: Proposed
- Date: 2026-12-13
- Context: D9 asked whether a semantic re-emit of two saved same-file entities
  under one id should be refused.
- Decision: it is refused iff dedup removes one of the saved entities. If the
  merge replaced the file's stored records before dedup, the entity left
  through extraction and the write goes ahead, like any deleted symbol.
- Alternatives: always refuse (the PR #4 status quo ante); never refuse (the
  fork today, untested).
- Consequences: D9 needs no separate rule; it gets a test for each branch.

## 11. NFRs

| ID | Requirement | Target | Verified by |
|----|-------------|--------|-------------|
| NFR-01 | No false refusal for a symbol a changed file lost | 0 refusals | `test_incremental_extract_writes_when_a_changed_file_lost_a_symbol` (fails on upstream today) |
| NFR-02 | No silent dedup loss of a saved entity | refusal in every F1-style case | new test: shared-type renamed pair plus one fold, `collapsed`-equivalent ≥ 1 |
| NFR-03 | `Dropped` path counted | refusal | new test: same id, two files, concept type |
| NFR-04 | `graph.json` unchanged by the accounting | byte-identical output with and without the guard armed | existing `to_json` tests plus one comparison |
| NFR-05 | Extra peak memory | < 50 MB at 10^5 nodes | one timed run with `tracemalloc` on a generated graph |

## 15. Change impact

```mermaid
flowchart LR
    DedupPy["graphify/dedup.py"]:::changed
    BuildPy["graphify/build.py"]:::changed
    ExportPy["graphify/export.py"]:::changed
    CliPy["graphify/cli.py"]:::changed
    WatchPy["graphify/watch.py"]
    ShrinkTests["tests/test_dedup_shrink_refuses_force_write.py"]:::changed
    DedupPy --> BuildPy --> CliPy
    ExportPy --> CliPy
    WatchPy -. "own _check_shrink; out of scope" .-> ExportPy
    classDef changed fill:#fff8c5,stroke:#9a6700
```
[Open diagram in browser](identity-shrink-check_images/identity-shrink-check.html#diagram-03-15-change-impact) <!-- design-spec:viewer -->

`watch`/`update` use their source-aware `_check_shrink`, not this guard; they
are out of scope.

## Open questions

1. Is a 10^6-node graph a case to design for? If yes, the saved keys should be
   streamed rather than held as a set.
2. Should the refusal list the lost ids (capped, say, at 20), or only count them?
3. Upstream first or fork first? The fix touches upstream's #3774 guard. It
   could go upstream as the #5975 fix, with the fork's PR #4 reverted when it
   lands.

Approve or correct before I implement.
