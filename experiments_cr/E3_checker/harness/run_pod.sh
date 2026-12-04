#!/bin/sh
# E3 pod run script (README_RUN.md section 2): checks, (a) KATs, (b) the counted 150-rule run, (c) scoring.
set -eu
echo "start $(date -u +%Y-%m-%dT%H:%M:%SZ)"
/tools/promtool --version
python3 --version
cd /e3 && sha256sum run_e3.py scengen.py oracle_e3.py e3util.py prepare_bundle.py kat_e3.py bundle_e3.jsonl \
          selx-linux-amd64 score_e3.py E3_SAMPLE.csv run_pod.sh > /out/INPUT_SHA256.txt && cat /out/INPUT_SHA256.txt
install -m 0755 /e3/selx-linux-amd64 /tmp/selx && /tmp/selx --version
mkdir -p /out/results /out/runs /out/witnesses /tmp/e3tmp
nproc; free -g || true

# (a) KATs (must be all_pass = true; the run stops otherwise)
python3 -B /e3/kat_e3.py --promtool /tools/promtool --selx /tmp/selx --K 150 \
        --out /out/results/KAT_RESULTS_pod.json --run-dir /out/runs/kat_pod 2>&1 | tee /out/runs/kat_pod.log
python3 -c "import json,sys; d=json.load(open('/out/results/KAT_RESULTS_pod.json')); print('KAT all_pass', d.get('all_pass')); sys.exit(0 if d.get('all_pass') else 3)"
touch /out/KAT_PASS
echo "kat done $(date -u +%Y-%m-%dT%H:%M:%SZ)"

# (b) the counted run
python3 -B /e3/run_e3.py --bundle /e3/bundle_e3.jsonl --promtool /tools/promtool --selx /tmp/selx \
        --out /out/runs/e3_run.jsonl --witness-dir /out/witnesses --tmp-dir /tmp/e3tmp \
        --workers 14 --K 150 --batch 10 --max-mode-seconds 1800 2>&1 | tee -a /out/runs/e3_run.log
echo "run done $(date -u +%Y-%m-%dT%H:%M:%SZ)"

# (c) scoring (in the pod, per the compute-placement rule)
python3 -B /e3/score_e3.py --run /out/runs/e3_run.jsonl --sample /e3/E3_SAMPLE.csv --out-dir /out/results
echo "score done $(date -u +%Y-%m-%dT%H:%M:%SZ)"
