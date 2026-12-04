# Third-party notices

The code in this repository is the authors' own (MIT, `LICENSE`). Third-party software is not vendored: Python
packages are installed with pip (`requirements.txt`), the engine oracle (`checker/fuzz/oracle/`) downloads its Go modules
(`github.com/prometheus/prometheus` v0.315.0 and its dependencies, Apache-2.0 and others, pinned by `go.sum`) when it is
built, and the live harnesses pull public container images by digest (Prometheus, Alertmanager, kube-state-metrics,
Istio, Sock Shop, Online Boutique, the OpenTelemetry demo and Collector, curl, netshoot, Toxiproxy). Prometheus,
promtool, Alertmanager, Grafana, Go and Alerta are installed separately under their own licences.

## Third-party data: public alerting and recording rules

The rule corpus (`corpus/`) is a collection of public Prometheus alerting and recording rules. **The text of a rule
(expression, labels, annotations) is included only when its source licence permits redistribution with attribution**
(0BSD, Apache-2.0, BSD-2-Clause, BSD-3-Clause, CC-BY-4.0, CC0-1.0, ISC, MIT, Unlicense, WTFPL). Every other rule is
included as provenance only (text fields `null`, `text_withheld: true`) and can be restored from its pinned source
commit with `corpus/refetch_corpus.py`. Each record names its source: `source_repo`, `commit_sha`, `file_path`,
`source_url`, `licence`. Details and counts: `corpus/LICENCES.md`.

Included rule text, by source:

| Source | Pinned commit | Licence | Attribution |
|---|---|---|---|
| prometheus-operator/kube-prometheus | 799f3d73b5ad | Apache-2.0 | The kube-prometheus authors |
| samber/awesome-prometheus-alerts (`_data/rules.yml`) | 822af1e59938 | CC BY 4.0 | Samuel Berthe and contributors, https://samber.github.io/awesome-prometheus-alerts/ |
| monitoring-mixins/website (generated mixin rules) | 97c701c0918b | licence of each upstream mixin (Apache-2.0 or MIT for the included rules) | the authors of each mixin (`corpus/pilot_mixins/sources.json`) |
| 785 public GitHub repositories | per file (`corpus/github/files.jsonl.gz`) | MIT, Apache-2.0, BSD-3-Clause, Unlicense, WTFPL, ISC or CC-BY-4.0 (per repository, as reported by the GitHub API) | the authors of each repository (`source_repo`) |

The same applies to rule expressions that appear in per-unit result tables (column `expr` of
`data/accuracy_reference/*/PER_UNIT*.csv`, `[text withheld: licence]` otherwise) and to the five promtool
reconstructions in `applicability/promtool/`, which copy rules from kube-prometheus (Apache-2.0), the Alertmanager
mixin as published on monitoring-mixins/website (Apache-2.0) and rajadilipkolli/spring-boot-microservices-series-v2
(MIT); each file names its source and licence in its header.

Third-party rule text keeps its own licence; neither `LICENSE` nor `DATA_LICENSE` relicenses it.
