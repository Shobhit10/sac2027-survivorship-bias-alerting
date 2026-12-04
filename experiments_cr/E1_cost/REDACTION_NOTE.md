# Redaction note (public copy only)

Two harness files of this folder differ from the files hashed in `HARNESS_LOCK.md` only by the values of three static
labels of the synthetic `kube_pod_info` series that the exporter writes: a node name copied from the test cluster and
two private addresses were replaced by neutral values (`node-0`, and the documentation addresses `192.0.2.9` and
`198.51.100.1` reserved by RFC 5737 for examples). No guard rule, decision or
analysis reads these label values. The original files are kept with the authors.

| file | SHA-256 as locked | SHA-256 of this copy | values replaced |
|---|---|---|---|
| `harness/exporter_e1.py` | `5BEBCF45094E949D03659E58D181153D0A903BD8B393D1185EB5EE527AD5A407` | `717978B3FA10D0AB0FEFB44791DDF4E390D8162A0397EF27682238D9F6BA37B1` | 3 |
| `k8s/cm_e1.yaml` | `40ED5DAFED0D4D205BEC3EDCCD808291F809CFCFF858765C74D6A523CD8C2431` | `F4F8B8A4C871ED6FF30B25C81FF0573644912D38C81927400770688449B2EB72` | 3 |
