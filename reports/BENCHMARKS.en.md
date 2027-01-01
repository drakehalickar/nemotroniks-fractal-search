# Reproducible results — independent synthetic search experiments

All results below are local CPU experiments on generated data, SQLite and Python 3.12.10 (Windows, NVMe SSD). No private database is distributed. The included scripts regenerate the input. Timings are medians and p95 where noted, not universal latency guarantees. A reopened SQLite connection is not an OS-cold cache; the OS cache was not flushed.

## 1. Provenance regressions (v0.1.1 versus the vendored experimental patch)

Source label is the default origin key instead of node ID; explicit operator-assigned group keys are separately namespaced. Equal cue/entity/group registrations keep distinct source/verifier attestations without extra ranking votes. Structural disjoint-path ranking is optional; it is not proof of source independence or truth. Relevance remains default. Migration cannot reconstruct previously discarded attestations or distinguish an old implicit node-ID group from an explicitly identical one. Back up an existing database before migration. Query-only applies to SQLite connections, not OS file permissions.

| Synthetic probe | v0.1.1 | Patch |
|---|---:|---:|
| Original + regression tests | 171/171 | 189/189 |
| Unclosed connections in instrumented process | 165/326 | 0/355 |
| Same-source duplicates grouped correctly | 0/100 | 100/100 |
| Two independent routes vs stronger short path, relevance | 1/100 | 1/100 |
| Same, corroboration | — | 100/100 |
| Shared hub vs separate routes, relevance | 26/100 | 26/100 |
| Same, corroboration | — | 100/100 |
| Strong signal vs multiple weak paths, relevance | 100/100 | 100/100 |
| Same, corroboration | — | 0/100 |
| Mixed-language ambiguity, correct abstention | 120/120 | 120/120 |
| Exact cue intersection, correct | 120/120 | 120/120 |
| Both cue source registrations visible | 0/120 | 120/120 |

400 structural cases, 6056 graph nodes/4956 edges; 20,240 synthetic entities and 61,200 cues, 240 closed-vocabulary queries. The negative row matters: the two ranking modes answer different questions. Source labels can be incorrect; a copied item under another label is not automatically recognized unless its origin is known. Raw: `results/provenance-before.json`, `results/provenance-after.json`.

## 2. Actual SSD scale: 100k and 1M records

| Corpus | Build time | SQLite file (MiB) | Peak process RSS (MiB) | Correct queries (2 passes) |
|---|---:|---:|---:|---:|
| Original 10k rich + 10k entities | 17.42 s | 48.36 | 29.23 | 840/840 |
| Patch 10k rich + 10k entities | 18.13 s | 50.71 | 29.23 | 840/840 |
| Patch 100k rich + 100k entities | 202.07 s cumulative | 505.96 | 30.56 | 840/840 |
| Patch 1M records total, 100k entities | 684.71 s cumulative | 1832.36 | 41.31 | 840/840 |

The final 900k were compact record-only additions, not rich documents, graph nodes, or additional associations. WAL checkpoint -> zero bytes. Separate persisted counts verified 1M records/all verified, 20,390,330 posting rows, 100k association entities, 304k cues, 347,430 attestations; SQLite quick_check=ok. At 100k, 5,098,232 posting rows and quick_check=ok. Raw: `candidate-100k.json`, `candidate-1m.json`, `verify-*.json` under results.

100k/1M repeat-pass exact ID latency p50/p95 = 20.883/21.662 ms and 106.549/119.841 ms; cue intersection = 14.682/16.062 ms and 15.496/16.609 ms. The first 100k broad queries took 1.55–2.12 s and raised process RSS to 226.5 MiB; there is no gold factual answer for these broad queries. At 1M, exact lookup through the existing index measured only 0.0035 ms, but the old global active COUNT (~35.47 ms) and full assoc scan (~69.57 ms) dominated. See `exact-profile-1m.json`. WAL/NORMAL is not identical to FULL durability under a power loss. OS file cache is not process RSS.

## 3. Compressed binary range catalog vs B-tree

Sorted key-to-posting pages are zlib compressed, with a balanced binary directory. For 100k then 1M IDs with the same 100k association entities, builds took 0.743 and 2.490 seconds; indexes (not source data) were 2.214 and 7.589 MiB. ID leaves: 196 and 1954. A routed exact ID required at most 9 and 12 nodes respectively, one page per search. The corpus has 202,019 cue keys / 304,000 postings and 415 cue leaves. Flat SQL cue B-tree took 0.556 s, 14.836 MiB; the source already had the ID B-tree. Peak working set of the paired experiment ~33.4 MiB.

434 distinct generated queries x2, **868/868** for each method and corpus at its declared scope; 280 known targets and 154 expected abstentions per pass. Original API only rerun for full 1M, not the logical 100k subset. Original API supports additional fuzzy behavior; compare exact cases only. Both new methods emit provisional first candidates; the original first result is available after full retrieval. Repeat pass:

| 1M records / 100k entities | First p50/p95 ms | Full p50/p95 ms |
|---|---:|---:|
| Exact ID, original retrieval API | 112.582 / 124.381 | 112.584 / 124.383 |
| Exact ID, catalog | 0.158 / 0.172 | 0.201 / 0.227 |
| Exact ID, direct SQL | 0.024 / 0.028 | 0.038 / 0.042 |
| Cue intersection, original | 15.904 / 17.216 | 15.906 / 17.218 |
| Cue intersection, catalog | 0.436 / 0.504 | 0.617 / 0.944 |
| Cue intersection, flat cue B-tree | 0.031 / 0.036 | 0.084 / 0.098 |

At 100k, full exact ID p50/p95 catalog .198/.237 ms and SQL .037/.043 ms. The catalog is compact but SQLite is faster. The speedup versus original comes from avoiding unnecessary scans, not a novel mathematical advantage of binary splits. The benchmark checks budgets (posting, page/node visits); low budgets return incomplete without resolving. Sixteen dedicated tests cover collisions, mixed-cue routing, absence, ambiguity, stale snapshot/rebuild and real CLI. A deliberately wrong first provisional candidate is corrected at final; when interrupted after it, no resolved answer is emitted. Raw: `fractal-paired.json`.

## 4. Hybrid hierarchical metadata map + SQL B-tree

Explicit metadata from the same synthetic 1M snapshot: /section/band/section/group for 100k rich records; /compact/band/block for 900k compact records (numerical grouping, not learned semantics). 4322 map nodes and 4200 leaves. Sidecar 186.55 MiB and map 0.607 MiB, constructed in 4.71 s; final benchmark peak query RSS 33.26 MiB. It contains metadata and cue index, not copies of source texts. Build RSS not measured. Exact IDs use existing SQL index. Hard scope union is nonoverlapping; cue scope is applied before ranking. Hints are only priorities: complete remainder is required. Exact per-node group summaries can prove a hint impossible, in which case skip that branch and search the full permitted scope.

585 independent generated cases x2, **1170/1170** expected outcomes both flat and hybrid; 1793/1793 exact targets per pass, no loss of recall. 50 wrong-hint queries returned all 789 expected records; 30 two-branch queries returned all 60. Correct expected truncated/unknown/ambiguous/invalid scope outcomes are not misreported as resolved. Twenty dedicated regressions, including budget after preliminary candidate and actual CLI. Flat control has exactly the same B-trees, predicates, hard scopes and cue ranking, ignores optional hint staging. Logical route counts are not physical SQLite page visits. Repeat pass timings:

| Category | Flat first p50 | Hybrid first p50 | Flat full p50/p95 | Hybrid full p50/p95 (ms) |
|---|---:|---:|---:|---:|
| Exact ID | .0410 | .0419 | .0588/.0800 | .0602/.0770 |
| Known scope + group/mark | .0485 | .0456 | .0679/.0957 | .0655/.0855 |
| Two branches | .0650 | .0528 | .1146/.1496 | .0905/.1110 |
| Right hint + complete remainder | .0387 | .0478 | .1158/.1354 | .1508/.1874 |
| Wrong hint + complete remainder | .0398 | .0422 | .1172/.1633 | .1210/.1572 |
| Alias scoped before ranking | .0459 | .0487 | .0756/.0953 | .0796/.1156 |
| Broad group, wrong hint (truncated) | 7.152 | 7.150 | 7.1943/7.4532 | 7.2225/7.6270 |
| Broad compact (truncated) | 22.888 | 22.836 | 22.9594/23.1749 | 22.9153/23.1200 |

Negative finding: a right hint can add overhead because the remainder still must be searched. Before pruning, broad wrong hint incurred 14.655 ms hybrid vs 7.239 ms flat. Intermediate leaf-scan pruning itself had Python overhead. Exact node summaries got hybrid back to 7.2225 ms vs flat 7.1943 ms, without lost recall. No universal speed advantage; useful control/provenance/partial results and explicit completeness are the design motivation. Raw paired results for all three iterations: `hybrid-unpruned.json`, `hybrid-leaf-pruned.json`, `hybrid-final.json`.

## Scope and next research questions

The corpora and labels are synthetic. Results do not establish accuracy on free natural language, false-link robustness at real-world scale, learned semantic hierarchy, concurrent writers, graph scaling to 1M nodes, arbitrary general intelligence or production readiness. User-facing integrations should keep exact B-tree queries and enforce a separate context/authorization boundary. Source/metadata maps are not cryptographic verification. On-disk tests and numeric bounds are reproducible, but real corpora, fuzzy/semantic routing and independently reviewed held-out tasks remain necessary.

