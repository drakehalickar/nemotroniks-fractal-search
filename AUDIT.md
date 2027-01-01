# Publication validation

This source-only staging package was validated in a fresh temporary copy (no prior Git history or database included):

- End-to-end smoke: 128 generated records, real catalog and hybrid CLI; exact ID, wrong-hint fallback and ambiguous alias correct.
- Unit/integration/regression suite: **225/225 passed** (189 vendored toolkit, 16 binary catalog, 20 hybrid), ~3 seconds on the test machine. All 468 instrumented SQLite connections in the test process closed. Subprocess connections are outside that instrumentation.
- Portable scale entry point generated a separate 3000-record synthetic fixture; persisted count/quick_check=ok, strict unknown/ambiguous statuses and duplicate attestations passed; SQL profiling entry point ran.
- Both paired full-scale search benchmark entry points reran successfully from the temporary copy against an independently generated existing synthetic 1M-record snapshot opened read-only. All expected result checks passed; source fingerprint unchanged. The original historical timing measurements are preserved under results; validation did not substitute new timing numbers. The 1M database itself was not copied into this package or regenerated during this packaging check.
- Windows/Python 3.12 tested; portable RSS fallback included for Unix-like platforms but not verified there.
- Text-only intended files; no database, key, credential, hidden Git history, symlink or user data. Raw JSON parsed, path/credential pattern scan applied, and an ambiguous synthetic fixture label replaced by a neutral equivalent. The sole public repository namespace is the upstream license attribution in NOTICE.

MANIFEST.sha256 lists each included regular file except itself. This is a content manifest, not a claim of cryptographic authenticity or production security. No external publication was performed by this staging validation.

## Update validation
238/238 tests and 610/610 SQLite connections closed in instrumented test process; 128-record CLI smoke, 3000 generated records and v2 catalog/hybrid rebuild/read, origin and snapshot controls, provenance benchmark all passed. Historical 1M timing was not rerun. This tree is an update of public source history, not a new root; tracked files only in the refreshed manifest.
