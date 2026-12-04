# Exposure as shipped: the configuration sample (Section 4.3, Figure 4b)

A witness shows that a flagged rule can resolve unsupported under the declared model, but the configuration that ships
with the rule may make the witness world impossible (for example one target per series group). From the 1,771
accessible, non-pilot witnessed rules we drew a protocol-locked stratified sample of 100 (`PROTOCOL_C4.md`,
`PROTOCOL_C4.sha256`) and classified, for each rule, the public configuration that ships with or targets it as
*supported* (it permits the witness world), *contradicted* or *unknown*, citing the files for each decision
(`c4/evidence.jsonl`: short facts, URLs and commit SHAs). As stated in the paper, one analyst did the classification
with the help of an AI assistant; no independent expert validated the classes, and the intervals omit classification
error.

```
c4/frame.py, draw.py           frame of witnessed rules (frame.csv.gz) and the stratified draw (sample.csv, sample_sizes.json)
c4/inspect_repo.py, a2_*.py    helpers used to locate configuration files in the source repositories (network)
c4/analyse.py                  weighted class shares, stratified and cluster bootstrap intervals -> C4_RESULTS.json
promtool/                      five promtool reconstructions of four supported rules from three upstream sources
                               (build.py, R*.rules.yml, R*.test.yml, RESULTS.json; mutation_check.py)
```

`analysis/reproduce_paper.py` recomputes the shares and intervals of Figure 4b (9.5 %, 66.3 %, 24.3 %) and the derived
corpus-level estimate (about 168 rules, 2.0 % of 8,311) from `c4/sample.csv` and `c4/evidence.jsonl` with the
functions of `c4/analyse.py` (same seeds). Running `c4/analyse.py` itself also rebuilds an evidence table that needs
witness records of earlier checker releases, which are not included; its stored outputs are in
`../data/applicability/c4_results/`.

The reconstructions run offline: `cd applicability/promtool && promtool test rules R1_kubeprom_am_failed_to_send.test.yml`
(likewise R2-R5; all five report SUCCESS, `RESULTS.json`).
