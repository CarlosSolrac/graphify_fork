# Report: a salted-id scheme that cannot collide with ordinary ids (R1)

Status: design report, no code changed. Base `origin/v8` at `8a3d5438`.
Every claim is marked **[run]** (I ran it), **[code]** (read at the cited line) or
**[design]** (a judgement, not tested).

## 1. The problem

`_disambiguate_colliding_node_ids` (`graphify/extractors/resolution.py:1234`) gives each of
several same-id nodes a new id, `_make_id(source_key, old_id)` (`resolution.py:1309,1323`),
where `source_key` is the repo-relative path. A sourceless stub `Int` referenced from
`a.swift` and `b.swift` becomes `a_swift_int` and `b_swift_int`.

`_make_id` is `make_id` (`graphify/extractors/base.py:143`, `graphify/ids.py:221`), which
joins its parts with `_` and runs `normalize_id` (`ids.py:65`). `normalize_id` replaces every
run of non-word characters with `_`, collapses `_+` and strips `_` at the ends
(`ids.py:60-61`, applied at `ids.py:112-114`). So a salted id is an ordinary string in the same alphabet, and an
ordinary declaration can have exactly that string.

Inputs that make the same id **[run]**:

| input | id |
|-------|----|
| `make_id("a.swift", "int")` (salted stub) | `a_swift_int` |
| `make_id("a", "Swift_Int")` (class `Swift_Int` in `a.swift`) | `a_swift_int` |
| `make_id("a/swift", "Int")` (class `Int` in `a/swift.swift`; the stem drops the extension) | `a_swift_int` |
| `make_id("A_Swift_Int")` | `a_swift_int` |

Note the plan's example (a type named `A_Swift_Int`) does not collide by itself: a declared
type id is prefixed by its file stem, so it is `c_a_swift_int` in `c.swift` **[run]**. The
collision needs a declaration whose stem plus name spells the salted id, as above.

End to end **[run]** (Swift files, `extract` then `build_from_json`): `a.swift` =
`class A1 { var x: Int }` plus `class Swift_Int {}`, `b.swift` = a second user of `Int`.
`extract` returns two nodes with id `a_swift_int`: the stub `Int` (`pre_salt_id: int`) and the
real class `Swift_Int`. `build_from_json` folds them into one node silently. Which one
survives depends on node order: with the files as above the class survived and gained the
stub's `pre_salt_id: int`; an earlier run with a different file set kept the stub and lost the
class. So a real declaration either disappears or absorbs the stub's data, which is worse than
the plan's "can drop one stub's `pre_salt_id`". A `class Int` in `a/swift.swift` also produced a
duplicate `a_swift_int` **[run]**.

Why this cannot be patched inside the id alphabet **[design]**: every id passes through the
idempotent `normalize_id`, so every salted id `s` satisfies `normalize_id(s) == s`, and any
string with that property is also what `normalize_id` returns for the ordinary name `s`
itself. Any scheme that stays inside `normalize_id`'s output set can only make collisions
rarer. A collision-free scheme needs ids outside that set. Whether `normalize_id` itself must
learn them is the design question of Scheme A below; the builder normalizes at many sites
(`graphify/build.py:519-521,558,601,1549,1654,1798,2239,2292`).

The existing collision handling already shows the limit: the sha1 tail for paths that
collapse alike (#1522, `resolution.py:1317-1321`) fixes one pair, not the namespace. TypeScript
(`engine.py:7330`) and `DeclIdRegistry` (`ids.py:124`, `decl_salt` at `ids.py:117`) salt with
12 hex characters inside the same alphabet, so they carry the same residual risk.

## 2. Schemes

### Scheme A: a reserved marker character, no `normalize_id` change (recommended)

Salted id = `make_id(source_key) + "~" + old_id`, for example `a_swift~int`, keeping today's
sha1 tail for paths that collapse alike (#1522). `~` is outside `\w`, so `make_id` can never
emit it, and `old_id` is already normalized, so splitting at the **last** `~` is unambiguous.
`normalize_id` of such an id gives the stem-then-old-id string (`a_swift_int`), so the
normalized-id sites in `build.py` still see a familiar spelling. This is not exact for #1522
hashed ids (`key_hash~old` normalizes to `key_hash_old`, today `key_old_hash`), and
`dedup.py:343,613,740,874` test the raw id against `stem + "_"`, which an extensionless file
such as `makefile~build` would fail (reviewer, string-level only).

I first drafted this with `normalize_id` taught to pass `~` ids through, and with the raw path
as the prefix. The Fable review argued that neither is needed or good. What I confirmed myself
and what the reviewer ran is marked:

- The builder's endpoint sites test exact membership in the declared ids before they
  normalize (`build.py:552,599,2357-2359,2647`, per the reviewer); only undeclared endpoints
  and external stubs are normalized. A precedent for ids outside the alphabet exists:
  `ref:stylesheet:` ids (`ids.py:53`) are handled by guards (`build.py:522,556,2242,2290`),
  not by `normalize_id`. The reviewer rewrote the stub ids to `a.swift~int` with
  `normalize_id` unchanged, and `build_from_json` kept both stubs and `Swift_Int` with correct
  edges **[reviewer ran it; I did not re-run]**.
- One defect remains: `norm_to_id` (`build.py:520-523,2240-2243`) is last-wins over a set, so
  an unmatched old spelling such as `A_Swift_Int` resolved to the salted stub (reviewer run).
  The fix is "an ordinary id wins the normalized key, a salted id only fills gaps" at those two
  builders.
- A carve-out in `normalize_id` would leak into `make_id` (`ids.py:228` is a call to
  `normalize_id`), so `make_id("a", "~widget")` would keep the `~` and stop being unable to emit
  it. It would also break the caseless-stable guarantee (`ids.py:72`) and the multi-part
  contract test (`tests/test_id_normalization_contract.py:84-88`).
- A raw path would put `/` in ids, which the semantic id gate rejects, and a salted file node
  such as `x_y/x.c~x_y_x` makes `graph_has_legacy_ids` (`build.py:1798-1803`) return True
  (reviewer). So keep the normalized stem.

Changes:

- `_disambiguate_colliding_node_ids`: replace `_make_id(source_key, old_id[, salt])`
  (`resolution.py:1309,1321,1323`) by a helper that returns
  `make_id(source_key[, salt]) + "~" + old_id`. `pre_salt_id` (line 1329) and the
  `remap`/edge/raw-call rewrites are unchanged, since they key on old ids and paths.
  `_make_id`/`make_id` are unchanged.
- The two `norm_to_id` builders in `build.py`: the "ordinary wins" rule above.
- `graphify/semantic_cleanup.py:41`: `_SEMANTIC_ID_RE = ^[\w.:-]+$` rejects `~` **[code]**, so
  `merge-chunks` skips any chunk that carries a salted id (reviewer: `cli.py:6583-6600`). Whether
  a chunk ever does is unshown: subagents mint word-character ids and prompts carry no AST ids.
  Treat admitting `~` as optional on an untrusted-input gate; if adopted, keep a leading `~`
  rejected.
- `graphify/watch.py:413-419` (`_id_collision_partners`) finds salted nodes by
  `nid.startswith(make_id(rel) + "_")` **[code]**; a `~` id does not match, so incremental
  runs would stop pulling collision partners. It must read `pre_salt_id` instead.
- `graphify/extractors/resolution.py:5183-5184` (`_fold_go_types_into_context`) strips the salt
  with the same `make_id(path) + "_"` prefix **[code]**. The reviewer simulated the `~` salt
  and an incremental Go update diverged from the full build (bare `svc_server` instead of
  `a_svc_types_go~svc_server`); fix: read `pre_salt_id`. This is the same pattern as
  `watch.py:413-419`; grep for `make_id(` followed by `+ "_"` to find any more.
- Salted-vs-salted ties: `a_c~c_foo` (from `a.c`) and `a_c_c~foo` (from `a/c.c`) both
  normalize to `a_c_c_foo` **[run]**, and the `norm_to_id` builders iterate a set, so "salted
  fills gaps" needs a tie clause (no gap-fill when the key is ambiguous, or a sorted pick).
  Today those two are one id, a salted-vs-salted collision section 1 does not mention.
- `graphify/dedup.py:726-742` (`_extension_qualified_id`) is a second in-alphabet salt
  (`x_html_...`); TypeScript (`engine.py:7330`) and `DeclIdRegistry` are others. So
  "collision-free" holds only for the `resolution.py` salt unless those move too.

Rebuild cost: every stored graph holds old-form salted ids, so each needs one full rebuild.
Trigger: a versioned marker. `records_pre_salt_ids` (`export.py:221`) tests `is True`, so a
marker value `2` reads as unmarked to old code, and the new code treats an old `True` as
unmarked; the fallbacks fire (`cli.py:5316-5320`, `watch.py:3739`). Cost of mixing versions:
an old client reads a new graph as unmarked and rewrites it in the old form, and a new client
then rebuilds again, so a mixed-version team alternates full rebuilds. Writers hardcode `True`
at `extract.py:15555`, `cli.py:5896`, `watch.py:2470`, `build.py:75`, and 15 skill runbooks
write `{'pre_salt_ids': vouches_for_pre_salt_ids(ast)}` (count per the reviewer, e.g.
`graphify/skill-codex.md:474`, pinned by `tests/test_skill_pre_salt_ids.py`). The 15
`references/update.md` runbooks hardcode `merged_out['graph'] = {PRE_SALT_IDS_MARKER: True}`
(e.g. `graphify/skills/claude/references/update.md:157-158` **[code]**), and the skill `--update`
runbook has no full re-extract fallback (reviewer), so on an old-form graph it would produce a
mixed-form, unmarked graph; the fallbacks fire only at `cli.py:5316-5320` and `watch.py:3739`, so `vouches_for_pre_salt_ids` must return the
scheme number or every skill run is followed by a rebuild (those line cites are the
reviewer's). Merge drivers already drop the marker (plan decision). `_AST_CACHE_SCHEMA` can
stay: the per-file cache is written before salting (plan decision).

Effects:

- Saved queries: `graphify save-result --nodes` stores node strings in `memory/*.md`
  frontmatter (`graphify/ingest.py:367-369`, `cli.py:2687`). `reflect` drops saved nodes the
  graph does not know (`graphify/reflect.py:391-394`), so outcomes recorded against an old
  salted id stop counting after the rebuild **[code]**. `querylog` records no ids
  (`querylog.py:43-64`). The `.graphify_learning.json` sidecar is keyed by node id
  (`reflect.py:46,616`, reviewer) and goes stale the same way.
- Exports: `graph.json` and Cypher write ids as strings (`export.py:813`, escaped by
  `_cypher_escape`). `to_html` embeds data through `json.dumps` (`exporters/html.py:833`).
  Obsidian filenames come from labels, falling back to the id only for an empty label
  (`export.py:1026`). GraphML: `~` is legal XML; whether a stricter GraphML reader accepts it
  is **[unverified]**.
- MCP tools: `get_node` prints `ID: <id>` (`serve.py:3730`); lookups accept `label`, `node_id`
  or `id` (`serve.py:263`); `_find_node` matches ids (`serve.py:2540`, id tier near
  `serve.py:2481`). A typed `~` id still matches exactly (reviewer ran it). An old salted id
  typed after the rebuild no longer matches.
- Tests asserting salted ids need new expectations (three test files mention `pre_salt_id`;
  others name salted ids such as `a_swift_int`).

### Scheme B: an opaque digest id

Salted id = `~<12 hex>` of `sha1(source_key + NUL + pre_salt_id)`, with the readable parts only
in `label`, `source_file`, `pre_salt_id`. Same marker, rebuild trigger, `norm_to_id` rule,
semantic-id gate and `watch.py` costs as A (the digest has no stem, so it is not even found
by the `watch.py` prefix search).

Differences: it is short, it removes the #1522 special case, and it cannot be mis-split.
But ids stop being readable in `get_node`, Cypher, GraphML and logs, a leading `~` is open to
shell tilde expansion, and 12 hex is a probabilistic, not absolute, guarantee among salted
ids. A is deterministic and debuggable at the cost of longer ids; B adds nothing A cannot do.

### Scheme C: collision-probing salt, no format change

Keep `_make_id`; in `_disambiguate_colliding_node_ids`, after computing `new_id`, compare it with
every id in the batch and in the stored context (`context_nodes`, `context_stub_ids`,
`resolution.py:1234-1241`), and append the existing sha1 tail while it equals a different node's id.

- Cost: no marker, no forced rebuild for graphs without the collision **[design]**.
- Problem: an incremental run must still match a full build. Whether a stub is renamed then
  depends on whether any other file, possibly an unchanged one, has the colliding id, so a
  new `class Swift_Int` in one file renames a stub id in another file, and incremental needs
  the same re-extraction of dependants that R2 added for stubs. It also fixes only the
  in-corpus collision; it does not stop a later `a/swift.swift` from creating one. The fix
  for the order is a rule (ordinary beats salted), which is a new non-local invariant.
- Effects: ids unchanged for all existing graphs, so saved queries, exports and MCP output are
  unchanged for graphs that never collided.

## 3. Comparison

| | A marker + stem | B marker + digest | C probing |
|---|---|---|---|
| Cannot collide with an ordinary id | yes, for this salt | yes (among salted ids: probabilistic) | no, per run |
| Touches `normalize_id` contract | no | no | no |
| One full rebuild per stored graph | yes | yes | no |
| Ids readable | yes | no | yes |
| Removes #1522 hash special case | no (kept) | yes | no |
| Incremental == full build | local rule | local rule | needs new non-local rule |

## 4. Recommendation

Do **A** (the `~` marker with a normalized stem, no `normalize_id` change). It is the only
option that is collision-free by construction for this salt and keeps ids readable. Gate it
behind a scheme-versioned marker (`pre_salt_ids: 2`) so the existing fallbacks trigger the
one-time rebuild, and change `vouches_for_pre_salt_ids`, the skill fragments, the "ordinary id
wins" rule, the semantic-id gate and the `watch.py` partner lookup in the same change.

Should it go upstream? Yes, but not as a fork-only change. Ids are the public identity of a
node in `graph.json`, so a fork that changes the salted form splits the fork from every
graph and merge driver upstream produces. It needs the maintainers' decision on `graph.schema_version`: the README
(`README.md:90`) reserves it for incompatible format changes and this is one, whereas the
fork's `pre_salt_ids` work deliberately left it at 1. Open an upstream issue with the section 1
reproduction first and wait for the answer before any code. C is a reasonable stop-gap only
if upstream refuses a format change; it should then be offered as a collision check that
fails the build loudly, not a silent rename.

R1 stays an accepted limitation in this fork until upstream answers. Its effect today is worse
than the plan states (a lost declaration, not a lost `pre_salt_id`), which is a reason to
file it soon.

## 5. What I verified

- **[run]** `make_id` on the inputs in section 1; the three-file `extract` +
  `build_from_json` reproduction (scratch script, not committed).
- **[code]** the file:line citations, read on `8a3d5438`; those marked "reviewer" were checked by the Fable review only.
- **[reviewer-run, not re-run by me]** the `a.swift~int` rewrite with `normalize_id` unchanged; the idempotence fuzz of `normalize_id`.
- **[unverified]** GraphML, Neo4j and HTML round-trips of a `~` id; passes inside `extract()` that run after salting (`extract.py:14371` on) with `~` ids; the effect on languages other than Swift (the salting is
  shared, so the mechanism is the same, but I only ran Swift).
