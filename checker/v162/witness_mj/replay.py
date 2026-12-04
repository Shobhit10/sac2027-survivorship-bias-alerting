"""Replay every multi-job witness file with promtool 3.15.0 -> results/MJW_REPLAY.json."""
import glob
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from silencecheck.promtool_io import run_promtool  # noqa: E402

out = {}
for d in ("witnesses_new", "witnesses_evalset"):
    files = sorted(f for f in glob.glob(os.path.join(HERE, d, "*.yml")) if not f.endswith(".rules.yml"))
    ok = [os.path.basename(f) for f in files if (lambda r: r[0] == 0 and "SUCCESS" in r[1])(
        run_promtool(os.path.basename(f), os.path.join(HERE, d)))]
    out[d] = {"files": len(files), "success": len(ok), "failed": sorted(set(map(os.path.basename, files)) - set(ok))}
json.dump(out, open(os.path.join(HERE, "results", "MJW_REPLAY.json"), "w", encoding="utf-8"), indent=1)
print(json.dumps(out))
