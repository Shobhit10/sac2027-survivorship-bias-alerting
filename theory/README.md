# Theory: model, proofs and machine checks

| File | Content | Paper |
|---|---|---|
| `FORMAL_MODEL.md` | the model of trusted resolution: slots, contributors, losses, runs and monitors | Section 2.3 |
| `PROOFS.md`, `PROOFS_v2.md` | hand proofs of the aggregate directionality (P2), certain resolution (P6, `PROOFS_v2.md` is the normative version), ratio rules and the indistinguishability argument (T3) | Section 2.3 |
| `F_CORE.md` | the syntactic core fragment of PromQL (7,626 of 8,311 corpus rules) | Section 4.1, Fig. 4 |
| `WARNING_PATH_PROOF.md` | the hand proof that an abstract form of the checker flags every hazard in the core fragment under the stated premises | Section 4.1, Fig. 4 |
| `smt/` | Z3 5.1.0 checks of the lemmas and of the guard theorem's single-series core: `python smt/run_all.py` (needs `pip install z3-solver==5.1.0.0`); 275 checks, results in `smt/results/` | Section 2.3 |

The proofs are hand proofs; the Z3 checks cover the abstract model, not the checker's code, the Prometheus engine or the
rule files (`smt/RESULTS.md`, "What this is and is not"). Some documents refer to file names of the authors' full
research record (for example `PAPER_S_MAIN.md` or `rq5_remedies/...`); the files that the paper's claims need are the
ones in this repository, located through `../RESULTS_INDEX.md`.
