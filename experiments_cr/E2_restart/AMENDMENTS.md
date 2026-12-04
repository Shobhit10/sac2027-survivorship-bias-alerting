# E2 AMENDMENTS (after the protocol lock of 2026-11-23T18:45:15Z; each before any E2 run unless stated)

- **A1 (24 Nov 2026 00:26 IST, before any run).** Block 1 order changes from C1, C3, C2, C4, C5, NF to
  **C1, C3, C2, C4, NF, C5**. Why: a C5 trial can leave a unit's latch firing after E (stuck, hypothesis H3) for up to
  about 20 minutes (until the restarted sidecar's rare combination reappears); if NF followed C5, such a latch would be
  counted as a false alarm in NF. No condition, n, measure or decision rule changes.
- **A2 (24 Nov 2026 06:04 IST; analysis code only, recorded with its hash; no rerun).** After the harness lock, `analysis/analyze_e2.py` gained the protocol's per-block view (Section 6: blocks reported separately and pooled; `summary_e2.json` key `by_block`), added about 04:08 IST before block 2 ended; no pooled number changes. SHA-256 at the lock 5225F905D49F93B581F9AB82E2CC3C0DC285A9544C940D0A440F16BCFB7CD592; now **89C3629F0A5BCB9953E2AEAB796448494B9E831096B4022F9F2E189AB0121C54**. `analysis/audit_e2.py` unchanged (AF26F760...D77D). New after the lock (report generator only): `analysis/make_tables_e2.py` FDF239AD378FDE93B60B74F56529517787675A57ED411D4420B031CF539EBADC.
