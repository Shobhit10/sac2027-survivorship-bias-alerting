# Redaction note (public copy only)

This folder is the incident demo of Section 1 (Prometheus 3.15.0, Alertmanager 0.28.1, unmodified Alerta 9.1.0 on
PostgreSQL, a synthetic four-replica service; two runs of two loss modes). In the copied scripts, configurations and
logs, the local folder of the demo became `<demo>`, the local tools folder `<tools>` (set `PS_TOOLS` to the folder that
holds `prometheus-3.15.0.windows-amd64` and `alertmanager-0.28.1.windows-amd64`), other local paths `<workspace>` or
`<repo>`, and the local user name `user`; one phrase that named a cloud product now says "cluster". The local Python
environment (`.venv`) and the runtime folder (`run/`, the database and process files) are not included. No timestamp,
count or event changed: `scripts/analyze.py` re-run on this copy writes the same `results/run_A/` and `results/run_B/`
summaries and timelines byte for byte. `CONSUMER_DEMO.md` describes the set-up, the runs and the results; the
paper's numbers are in `results/run_A/TIMELINES.md` (run A) and `results/run_B/TIMELINES.md` (scripted re-run).
