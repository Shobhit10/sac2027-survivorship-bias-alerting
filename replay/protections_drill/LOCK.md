# Drill 4 — LOCK (written before the first measured run)

Locked at 2026-10-16T14:53:00Z (UTC), before `python -B harness/launch.py` was started. One line per locked file: SHA-256 and path relative to `rq5_remedies/drill4_table2/`. Changes after this point are recorded in `AMENDMENTS.md` with the new full SHA-256.

Shipped guard check: `rules/v2c_paper-s-rq4.rules.yml` must equal the artifact's `artifact/paper-s-artifact/rq5/guard_contract/v2c/rules/v2c_paper-s-rq4.rules.yml` (a045e80ca9e5741ab3195032cea3a65423f9258a321172f99ed254f11e160786).

```
96289d4d95a76c9579e4c94b76c4574e68b61154938f7eeffd3b71c2fc490efd  PROTOCOL.md
85a4eb9c50e9bb07d88276f378daeafdb8d285b5653b8a9e6d798d8c3d11449f  analyze.py
9cf3c6e7f6eb93ee7ded2ffd4f3278bfc13d98e6c4b0514e846dffefdd7cda00  harness/lane.py
e8100f75a5ca486f4c3a107561a4b5e460015de64e60afcbeb257b9d27a428c3  harness/launch.py
78c77faad73fd5ef74a9256c3779497a300a491fbbc85120be8aef86b37b1f0a  harness/exporter_d4.py
2e7f2abac32a60fbc7f98987309f929871d0a16063f4ceaefd41a336e8481e49  harness/make_rules.py
b75d4ba34200dd7d494b9f7a27e230c8bd6f6392d4f3cdf79eaa40884dd6298b  harness/make_grafana.py
4ccc66465b1d2196f6b477cb62234f82538b79c26c08e08242c3653dd64a0dd1  harness/hashlock.py
a045e80ca9e5741ab3195032cea3a65423f9258a321172f99ed254f11e160786  rules/v2c_paper-s-rq4.rules.yml
53a69513525cac5b6b51509481e71bd412f23729bf5f7becbe19220d38088cc8  rules/d4_baseline.rules.yml
c6c61e92b18538924bc3fbcf99e41ee9ebcf525b030216a2df0a62ffbc3d064c  rules/d4_transplant.rules.yml
```
