# Community follow-up: declared origins and static snapshot admission (v2)
A community review identified a mixed-group overcount and a weakness in the old metadata-only stale guard. Both are fixed in this experimental prototype; this is not a security certification.

## Origin groups
Previously a source fallback and explicit group bearing the same or different label could count independently even for the same source. Actual v1 experiment: 200/300 expected origin counts, patched 300/300. The public benchmark independently reproduces the legacy origin definition against the actual new graph on 300 synthetic cases: 200/300 -> 300/300; all 200 control cases unchanged. Participating seed components link the same declared explicit group across sources, and the same source when either seed lacks an explicit group. This relation is transitive; distinct explicit groups without a fallback bridge remain separate. Non-participating target metadata is not evidence. Matching strings in distinct namespaces do not alone create a link. The strongest path still supplies a component's vote, not a sum of repeats. Declared groups do not prove true source independence; missing provenance can cause conservative undercounting.

## Static format v2
A deterministic local synthetic update of an equal-size SQLite record, leaving old size/mtime metadata equal, caused the old catalog to accept stale content and wrongly return an empty result. The new catalog and hybrid reject it as stale/incomplete and return the correct ID after rebuild. This demonstrates the risk, not the proven cause of an earlier intermittent freshness test.

- Full SHA-256 of DB and nonempty WAL at admission/build; physical bytes are read in 1 MiB chunks. Build verifies again before committing map metadata; catalog/hybrid v1 must be explicitly rebuilt (source DB schema is not migrated). SQL alias control now stores source content stamp.
- Session pins a read transaction and monitors ordinary SQLite commits on a separate read-only autocommit connection via PRAGMA data_version. Before/after results, cheap file identity/size/mtime/header checks and data_version reject changes. Full DB hashes are not repeated per lookup. Constructor failure cleanup verified. Old-format source stamps cannot silently be used.
- A raw out-of-band page mutation mid-session that preserves cheap checks and evades SQLite is outside the guarantee until the next strict admission. Sidecars are trusted artifacts; source hash is not a signature over map/pages and not cryptographic authorization. Physical checkpoint changes may conservatively require rebuild. No OS sandbox, no production security claim.

## Fresh validation
238/238 unit/integration tests (13 added from prior public 225), 610/610 instrumented SQLite connections closed (test process; not a subprocess guarantee). End-to-end 128-record smoke passed; 3000 synthetic records + 3000 association entities built in 6.315s (~16.2MiB, quick_check OK), both v2 indexes built and exact CLI queries passed. Provenance benchmark with 400 graph cases and 20,240 association entities gave 120/120 expected ambiguous / 120/120 correct intersections, all 120 selected repeated source attestations visible. New public origin benchmark 300/300.

Fresh snapshot cost benchmark, Windows/Python 3.12, warm cache, 5 strict admissions + 1000 checks per size:
- ~1 MiB: old stat p50 0.0242 ms; strict admission 2.530 ms; new session check p50 0.1283 ms.
- ~64 MiB: old stat p50 0.02375 ms; strict admission 55.476 ms; new session check p50 0.12875 ms.
Strict admission is O(bytes); admission overhead will matter on large files. Reuse reader sessions rather than hash all bytes for each lookup. Per-check cost remains similar at the two measured sizes. No new 1M paired-scale timings; earlier report/results are historical format v1 measurements, not evidence of v2 performance.

Reproduce: python smoke.py; python -m unittest discover -s tests; python benchmarks/check_connections.py; python benchmarks/benchmark_origins.py --output new-origins.json; python benchmarks/benchmark_snapshot.py --output new-snapshot.json. Numeric output snapshots in results/update_*.json. All fixtures local synthetic, no external inputs.
