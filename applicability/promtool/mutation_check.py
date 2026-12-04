"""Non-vacuity check of the reconstructions: in each faulty-with-loss test, replace the late (post-loss) expectations
by the faulty-no-loss expectations (alert still firing). promtool must FAIL every mutant.
    python -B promtool/mutation_check.py -> promtool/MUTATION_CHECK.txt"""
import glob
import os
import pathlib
import subprocess
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common_v2 as C  # noqa: E402

out = []
for f in sorted(HERE.glob("R*.test.yml")):
    t = yaml.safe_load(f.read_text(encoding="utf-8"))
    loss = [x for x in t["tests"] if x["name"] == "faulty-with-loss"][0]
    nol = [x for x in t["tests"] if x["name"] == "faulty-no-loss"][0]
    late = {c["eval_time"]: c for c in nol["alert_rule_test"]}
    loss["alert_rule_test"] = [late.get(c["eval_time"], c) for c in loss["alert_rule_test"]]
    m = HERE / ("_mut_" + f.name)
    m.write_text(yaml.safe_dump(t, sort_keys=False, width=200), encoding="utf-8")
    p = subprocess.run([C.PROMTOOL, "test", "rules", m.name], cwd=HERE, capture_output=True, text=True)
    out.append(f"{f.name}: mutant exit {p.returncode} -> {'detected (FAILED as expected)' if p.returncode else 'NOT DETECTED'}")
    m.unlink()
(HERE / "MUTATION_CHECK.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
print("\n".join(out))
