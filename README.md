# Nemotroniks Fractal Search — experimental CPU memory indexes

**A reproducible research prototype, not a production memory service or general semantic AI.** We investigated two approaches on a synthetic SQLite corpus: a compressed, balanced binary catalog and a hybrid hierarchical metadata router with ordinary SQLite B-trees. Both can emit provisional candidates and a separate final status. The second approach is a design direction, not a claim that a custom tree outperforms SQLite.

## Why it matters

On 1M synthetic record IDs, the original full retrieval had a median of 112.584 ms in a paired comparison; the binary catalog took 0.201 ms, and direct SQL B-tree took **0.0376 ms**. The hybrid routed exact ID through the B-tree (~0.060 ms including metadata/output checks), then used a hierarchical map for explicit scopes and hints. False hints are never hard filters: search continues over the rest of the permitted space unless the budget runs out. See [English technical report](reports/BENCHMARKS.en.md) or [Русский отчёт](reports/BENCHMARKS.ru.md) and [raw measurements](results/).

## Quick start (no dependencies)

Python 3.12 was used for measurements; the code uses Python standard library. Run in the repository root:

```sh
python smoke.py
python -m unittest discover -s tests
````

The smoke creates a temporary 128-record synthetic fixture, builds both indexes and checks real JSON-lines CLI calls. Tests use tiny sterile fixtures; they do not need any downloads, GPU, existing database or external service. The first event is a provisional candidate, never an authoritative final result.

## Reproduce the SSD-scale experiment

The dataset is generated, not distributed. Use a fresh output directory, ensure disk space and budget. The original experiments used a Windows NVMe SSD and SQLite WAL/NORMAL. Build 10k, extend to 100k full records + corresponding 100k association entities, then add 900k **compact records only**, not 900k rich documents or association entities. The two scales use the same 100k cue corpus. The final SQLite file was ~1.79 GiB; additional indexes need space. Timings depend on hardware and cache. The default reserve is 30 GiB; set an appropriate `--min-free-gib` if reproducing on a smaller dedicated disk. No OS cache flush is performed.

```sh
python -c "from pathlib import Path; Path('work').mkdir(exist_ok=True)"
python benchmarks/scale_benchmark.py --db work/fixture.sqlite3 --target 10000 --assoc-target 10000 --output work/10k.json --max-sec 180
python benchmarks/scale_benchmark.py --db work/fixture.sqlite3 --target 100000 --assoc-target 100000 --output work/100k.json --max-sec 900 --resume
python benchmarks/verify_persisted.py --db work/fixture.sqlite3 --output work/verify-100k.json --quick-check --broad
python benchmarks/scale_benchmark.py --db work/fixture.sqlite3 --target 1000000 --assoc-target 100000 --output work/1m.json --max-sec 1800 --resume
python benchmarks/verify_persisted.py --db work/fixture.sqlite3 --output work/verify-1m.json --quick-check
python benchmarks/profile_exact.py --db work/fixture.sqlite3 --output work/exact-profile.json
python benchmarks/benchmark_fractal.py --db work/fixture.sqlite3 --out work/fractal
python hybrid.py build --db work/fixture.sqlite3 --out work/hybrid
python benchmarks/benchmark_hybrid.py --db work/fixture.sqlite3 --index work/hybrid --output work/hybrid-results.json
```

The fractal and hybrid full paired benchmarks intentionally require the above 1M fixture and fixed labels (they are not general benchmarks for arbitrary data). If a build is stopped early, do not call it 1M; resume explicitly only when the partial fixture is valid. `verify_persisted.py` checks on-disk counts, strict statuses and SQLite quick_check. `--broad` is supplied at 100k, not 1M; broad retrieval was already a measured bottleneck.

## Search example (after full build)

```sh
python catalog.py search --db work/fixture.sqlite3 --index work/fractal/index-1000000 --kind id --query ITEM-0999999
python catalog.py search --db work/fixture.sqlite3 --index work/fractal/index-1000000 --kind alias --query "paired0034 точка0034 left"
python hybrid.py search --db work/fixture.sqlite3 --index work/hybrid --query '{"group":1,"mark":1,"hint":"/compact","max_candidates":40}'
```

For PowerShell, set a JSON argument variable or use the tested Python subprocess invocation in `tests/test_hybrid.py` if your shell changes quotation marks.

Hybrid query schema: `id` or `alias` (mutually exclusive); `paths` (explicit hard scope; unknown/incorrect hard scope is never silently relaxed); `group` and `mark` (typed synthetic metadata); `hint` (soft priority only); `max_candidates`, `max_postings`. Search only returns candidates within explicit constraints. Broad or budget-exhausted operations return truncated/incomplete, not a resolved answer. ID reads use the existing source B-tree. Cue resolution is exact closed vocabulary, not fuzzy or learned semantics. A valid hint cannot prevent search of other eligible branches.

The compressed catalog is static: binary splits of sorted keys, bounded leaf/node/posting visits, distinct exact-ID and cue namespaces, zlib-compressed pages. The hybrid hierarchy derives from actual fixture metadata for rich records (section/band/section/group) and numerical ranges for compact records. Neither is a magical logarithmic algorithm for every query. Both read a pinned SQLite snapshot. The v2 format binds admission to full SHA-256 of DB/WAL; old indexes must be rebuilt. Between lookups an independent SQLite data_version monitor and cheap header/metadata checks detect ordinary committed updates. Full hashing is not done for each lookup. This is not a security certification or a guarantee against raw filesystem mutation mid-session. Source files are opened read-only. Concurrent updates, large real-world corpora, semantic paraphrases and full production authorization are untested.

## Provenance experiment

The vendored toolkit keeps source and verifier attestations without increasing cue score; unspecified graph origins default to document/source label. Relevance and structural disjoint-path ranking are separate modes, neither proves truth. Synthetic baseline/candidate probes and original toolkit source attribution are in [the technical report](reports/BENCHMARKS.en.md) and [NOTICE](NOTICE.md).

```sh
python benchmarks/provenance_benchmark.py --output work/provenance-recheck.json
```

For the original 0.1.1 baseline, obtain the public MIT upstream repository at the identified tag/commit in NOTICE, run the same script from that checkout, or pass its directory to `scale_benchmark.py --repo`. Do not use any private project files.

MIT, see [LICENSE](LICENSE). Feedback on reproducibility, limitations and negative results is welcome.

## Community review follow-up (snapshot format v2)
A mixed-group source counting defect and a size/mtime freshness weakness have been corrected in this experimental code. If one participating seed lacks an explicit group, matching source labels connect transitively; distinct explicit groups without a connecting fallback seed remain separate. Equal spelling across unrelated namespaces is not a link. This is conservative grouping of declared provenance, not proof of physical independence.

Static catalog and hybrid index formats now require a rebuild (v1 is rejected). The SQL alias control also stores its source content stamp. Full content SHA-256 at admission/build, then a pinned transaction with an independent data_version monitor and cheap checks, catches normal SQLite commits and content changes with unchanged metadata at admission. A raw out-of-band file mutation inside an admitted session is outside the guarantee; indexes are trusted artifacts. No certification or production deployment claim. The earlier 1M-scale timings are historical v1 measurements, not v2 timings. New bounded tests, overhead and limitations: [community update report](reports/COMMUNITY_UPDATE.en.md).

    python benchmarks/benchmark_snapshot.py --output work/snapshot-v2.json
    python benchmarks/benchmark_origins.py --output work/origin-v2.json
