# Accuracy reference (Section 4.2, Figure 4a)

The checker is scored against a protocol-locked mechanical reference that shares its formal model and identity
contract but none of its analysis. For each sampled rule the reference builds up to 4,000 small input worlds (targets,
series, values) in the Prometheus 3.15.0 engine, with and without removed targets, and searches for a world in which
deleting targets resolves, empties or replaces a firing alert key. A found world is replayed with promtool 3.15.0 on the
original rule text; a replayed hazard makes the unit positive (`H`), an exhausted search makes it negative (`N`, which
is not a proof of safety), and rules outside the harness grammar are out of model (`OOM`).

## Layout

```
mechanical/          world search (mechsearch.py), identity topology helpers, loaders (common.py)
mechanical_v2/       phase 1 (locked PROTOCOL.md + PROTOCOL.sha256): frame of 5,221 held-out rules (frame/), stratified
                     sample of 350 units (plan.py, draw_sample.py, sample/), reference construction (run_ref.py,
                     mech2.py, known-answer tests kat2.py and _kat/), verification (verify_ref.py), scoring
                     (score.py, score_v162.py, stats2.py, post_analysis.py, render.py)
mechanical_v3/       top-up of 525 units in the zero-count strata (locked PROTOCOL.md + PROTOCOL.sha256): plan_topup.py,
                     draw_topup.py, run_ref.py, merge_topup.py, score_topup.py (combined 875 units), bounds.py (recall
                     with the hazard-free strata at their one-sided limits), verify_topup.py
baselines/           the two linter baselines of Figure 4a: a naive detector of aggregations that drop instance, pod
                     and node, and pint with a strict policy (BASELINE_LINTERS.md, scripts/)
```

The engine programs are in `../checker/fuzz/` (Go oracle on the Prometheus 3.15.0 engine library and the world
generators). Results per unit are in `../data/accuracy_reference/` (`phase1/PER_UNIT.csv`, `ref_declared.jsonl`,
`topup/PER_UNIT_TOPUP.csv`, `ref_declared_topup.jsonl`, and the stored score files).

## Run

Requirements: promtool 3.15.0, Go 1.27.2 to build the oracle, the corpus unpacked and, for rules whose text is
withheld, restored (`corpus/refetch_corpus.py`).

```
cd checker/fuzz/oracle && go build -trimpath -o oracle.exe . && cd ../../..       # "oracle" on Linux/macOS
export PROMTOOL=/path/to/promtool SILENCECHECK_PROMTOOL=/path/to/promtool
cd accuracy_reference/mechanical_v3
python -B run_ref.py --sample sample/TOPUP.jsonl --contract declared --out ../../outputs/ref_declared_topup.jsonl \
    --wdir ../../outputs/witnesses --workers 2
```

The authors' runs took 10,843 s (phase 1, declared contract) and 27,920 s of per-rule search time for the top-up (about
4 h with two processes) on a laptop. The scoring scripts
(`score.py`, `score_v162.py`, `score_topup.py`) are kept as locked; they also read checker outputs of earlier
releases that are not part of this repository. `analysis/reproduce_paper.py` recomputes the published precision, recall,
intervals and bounds from the per-unit tables with the same estimator code (`mechanical_v3/score.py`, `bounds.py`,
`stats2.py`).
