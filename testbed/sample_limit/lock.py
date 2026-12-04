"""Write PROTOCOL.sha256: SHA-256 of every locked artifact (PROTOCOL.md s.10) + UTC time. Append mode for later
additions (the calibration selection). python lock.py [--append <label> <file>...]"""
import datetime
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOCKED = ["PROTOCOL.md", "driver/driver.py", "driver/cclib.py", "driver/promcfg.py", "driver/gen_plan_cc.py",
          "driver/plan_cal.json", "driver/plan_trials.json", "driver/gen_rules_cc.py", "driver/rules/cc-v11.rules.yml",
          "driver/rules/cc-v2c.rules.yml", "driver/rules/RULES_PROVENANCE.json", "driver/analyze_cc.py",
          "k8s/00-namespace-rbac.yaml", "k8s/01-app.yaml", "k8s/02-monitoring.yaml", "k8s/03-driver.yaml",
          "ops/run_driver.sh"]


def sha(p):
    return hashlib.sha256(open(os.path.join(HERE, p), "rb").read()).hexdigest()


def main():
    utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = os.path.join(HERE, "PROTOCOL.sha256")
    if len(sys.argv) > 2 and sys.argv[1] == "--append":
        label, files = sys.argv[2], sys.argv[3:]
        with open(out, "a", encoding="utf-8", newline="\n") as f:
            f.write(f"# {label} locked {utc}\n")
            for p in files:
                f.write(f"{sha(p)}  {p}\n")
        print(open(out).read())
        return
    if os.path.exists(out):
        raise SystemExit("PROTOCOL.sha256 exists: the protocol is already locked (use --append)")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# C5 protocol v1.0 locked {utc} (local hash record, not an external registry)\n")
        for p in LOCKED:
            f.write(f"{sha(p)}  {p}\n")
    print(open(out).read())


if __name__ == "__main__":
    main()
