# Guard v2c: design, premises and the counter-offset condition

| File | Content |
|---|---|
| `GUARD_V2C.md` | the design of guard v2c: engine facts of `rate` (Section 3.1), the counter-offset condition X with the offset-invariance lemma (Lemma 1') and its necessity (Lemma 1'', Section 3.3), Theorem 1' with its premises, the residual classes (Section 3.4), and the pre-registered experiments (Section 4) |
| `PREREG_V2C.md`, `PREREG_V2C.sha256` | the pre-registration of those experiments, hashed before they ran |
| `lemma1_check.py`, `model.py` | the engine check of Lemma 1' (5,001 random cases; X held in 4,265 and the rate was offset-invariant in all of them); needs the engine oracle built from `../../checker/fuzz/oracle/` (Go) |
| `repro_n1.py` | reproduces the counterexample that retired guard v2b (`../rules/v2b.sock-shop.rules.yml`, see `../../superseded/README.md`) |

The condition stated in the paper (Section 5.1) is X: for every bucket series with `n` samples in the rate window,
first value `x1` and increase `D`, either `D = 0` or `x1 * (n - 1) >= 1.1 * D`. The rule files in `../rules/` implement it
with a margin of 1e-7 (`GUARD_V2C.md` Section 3.3). Paths inside these documents refer to the authors' research
record; in this repository `lemma1_check.py` and `repro_n1.py` resolve the oracle and the v2b rules from the
repository root.
