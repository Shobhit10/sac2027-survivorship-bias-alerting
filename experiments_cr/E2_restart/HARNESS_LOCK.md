# E2 HARNESS LOCK (recorded before the first counted episode)

locked: 2026-11-23T20:23:01Z (24 Nov 2026 01:53 IST). Protocol SHA-256 unchanged since 2026-11-23T18:45:15Z; AMENDMENTS A1 (block order) applies.
Images (digests pinned in k8s/e2_all.yaml): Prometheus v3.13.2-distroless@sha256:64f71bb8...f05e; Alertmanager v0.33.1@sha256:9e082985...065d; kube-state-metrics v2.20.0@sha256:42cfe372...fc5b; pause 3.10@sha256:ee6521f2...917a; python:3.12-slim@sha256:a6e34c59...11b1.
Shakedown (not analysed as results): one smoke unit pair (q01 M1, r01 REF), fast mode, episodes C2, C4, C3, C5, 00:42-01:51; raw logs in runs/smoke; every action path exercised; analysis and audit agree (72 checks). Post-smoke change: analyze_e2.py computes re-fire and margin only for C1-C3 (no effect on any primary measure).
The smoke units q01 and r01 stay in the testbed for the counted episodes (their volumes hold smoke-era data older than the 15-min stored-decision window).

| SHA-256 | file |
|---|---|
| DB3408D145E032F53ADE9A578D1FAE059BDBB4E68FAE94DBF9F68625FB978134 | harness/podexp.py |
| 4BF4071315F17C3BB65EFB8BFEE51F24411DDA8C2D58F5928B8B54BBFC517E6A | harness/driver_e2.py |
| C1913BE8565FCDB0FC6EDD11376891A9EB31FC09583488A5D5817CD2B365FEB2 | harness/render_e2.py |
| 058CF4D8D1406D2206324A177FEEE2647FC2B813A59B8C0065631F07B01FDEBD | harness/rules/public.rules.yml |
| E3859DC72693F6B16C4A714C15AF3913C5E48E70276C84C85AEA99BED9B6EFA8 | harness/rules/v2c_persist.rules.yml |
| 5B9BE6C66594D7E9B325E7BAB38F51E1BEF67E0A8A709B39BE201CD4B995E553 | k8s/e2_all.yaml |
| 5225F905D49F93B581F9AB82E2CC3C0DC285A9544C940D0A440F16BCFB7CD592 | analysis/analyze_e2.py |
| AF26F760412464FB386C3E754F54D51926163166F40EB79F69F1A0BCE87AD77D | analysis/audit_e2.py |
| BAB145D7D9A1353A5619A798DB2014D794979676305FB31B6466222869ECBD58 | AMENDMENTS.md |
| 34A228C0CFFA141771638523812FDFFCAB0132D5A198712B57A5E610083B1739 | PROTOCOL.md |
