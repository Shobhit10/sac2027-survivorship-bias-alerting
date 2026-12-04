# LOCK — live within-pod study

Locked 2026-10-16T15:11:32Z (IST 2026-10-16 20:41:32), before the first counted trial. One line per locked file: SHA-256, two spaces, path relative to this folder. Any later change of a locked file is recorded in `AMENDMENTS.md` with its new full SHA-256.

d_N (near-threshold netem delay) = 80 ms (PROTOCOL.md §11 calibration); strong d = 400 ms; plans seed 20261016; hard stop 2026-10-16T20:00:00Z (20:00 UTC).

```
3fa3da7dcdca3ea040a4882cee5a48dcdd919f5c3f220ccdd654d11cefd77643  PROTOCOL.md
834864e1ad8c6ad37368776789a346fea4b00a8be3ea4f06dfd1c47d0a601184  analyze.py
80fec9871ce8c0fffaac130b649c2d9178ef818ba7b765e58b9a6d79b1403f0e  lib/analyze_v2c.py
b115a6c6d4a0a38250921f8762aee26fbc2d86cf939c7d5535915b808e17d185  driver/driver_wp.py
bf76f3401d08bb80d41fc7a21b93b6f1ef59e429a69bb390d69a22e0e798e61f  driver/make_driver_wp.py
6ee4fd31bd2cd1a04b058621daebec250778af7341c75fee9e6ec27942672e75  driver/gen_plan.py
1e0b96088a753f24ac4bb457142e893f0a48aa9beab202774433a61ce394c648  driver/plan_a.json
e65a3b453e7517f245693effc7d8746aea7a1ea4868f5bd9104877274a7c25e6  driver/plan_b.json
fb77a198bcf21cf0fc9443485419a30542dabd10a06e1cb9a18fcc2c8e6f5ada  infra/cfgswitch.py
f994bccc6be56e91fa13040a2177fa8e1725a0ce5d1da83c8f184ab1939bfd41  infra/render_wp.py
6b82f802acda1547de4490a7b6e60ea79018b82e8879aeb96fdcf3228e46fca3  infra/out/40-monitor-a.yaml
8622e009e4b672b6076fd7898c6ec5d6e5a52b88b0aa7f353d31d813c04ab06a  infra/out/40-monitor-b.yaml
e7ed6a515cf933a2b60b88d08020f629edcbccfac4bacdb1337e6786016d4fff  infra/out/prometheus-a.yml
215c55df0c68f807cd1cbf9d032b30971392801c97e89007d0c6d8d5277779df  infra/out/prometheus-b.yml
fead7156f167d0b3c516d8c2a332b30a029735224ac7765a9c836d454b76efde  infra/out/50-driver-cfg-a-final.yaml
ecc24bd963e80559f7bc153e8218dd84a6e55be164e876b0911d1628cbf54d07  infra/out/50-driver-cfg-b-final.yaml
680f05f5bd685ddbadaacc2a9814c31bf34e08a3681576d0ad847af2af46915a  infra/out/60-driver-job-a-final.yaml
1cd1820eeb7ac52a50883a7569b3d9654a9f3786fda45d44bdaf1aad85de1ba9  infra/out/60-driver-job-b-final.yaml
2ce868ee041eccf796b1de60d378e6fe1413c52abe60cc6e6b8d0ae26262fb05  ops/fetch.py
```

Inputs read-only from ../v2c_live (verified unchanged): driver_v2c_ll.py dd9026b8f9a1b0b0d88ae5160926c7a70103684eacddacb1efcf843b2b44adfc; rules/v2c_live_sock-shop.rules.yml d8a7be9be3e23b921bd515b6a23c71aa9d07c9e8be8ad31ebcd77e74b1b52d1e; driver/inj_v2c_eph.sh aefa5b50d2c58f47af9b212899100f1544c20aae0f8da15c34d5c54320772a9a; driver/k8s.py c9f227334c66690795b6003fb0ae98cd2ab3d6ed23daa6508454168917960210; analysis/analyze_v2c.py 80fec9871ce8c0fffaac130b649c2d9178ef818ba7b765e58b9a6d79b1403f0e.
