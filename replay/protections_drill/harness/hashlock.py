"""Write LOCK.md (SHA-256 of the locked files, relative paths). Run once, before the first measured run."""
import datetime
import hashlib
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FILES = ["PROTOCOL.md", "analyze.py", "harness/lane.py", "harness/launch.py", "harness/exporter_d4.py",
         "harness/make_rules.py", "harness/make_grafana.py", "harness/hashlock.py",
         "rules/v2c_paper-s-rq4.rules.yml", "rules/d4_baseline.rules.yml", "rules/d4_transplant.rules.yml"]


def sha(p):
    h = hashlib.sha256()
    with open(os.path.join(ROOT, p), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


if __name__ == "__main__":
    if os.path.exists(os.path.join(ROOT, "LOCK.md")) and "--force" not in sys.argv:
        sys.exit("LOCK.md exists; changes go to AMENDMENTS.md")
    t = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    L = ["# Drill 4 — LOCK (written before the first measured run)", "",
         "Locked at %s (UTC), before `python -B harness/launch.py` was started. One line per locked file: SHA-256 and"
         " path relative to `rq5_remedies/drill4_table2/`. Changes after this point are recorded in `AMENDMENTS.md`"
         " with the new full SHA-256." % t, "",
         "Shipped guard check: `rules/v2c_paper-s-rq4.rules.yml` must equal the artifact's"
         " `artifact/paper-s-artifact/rq5/guard_contract/v2c/rules/v2c_paper-s-rq4.rules.yml`"
         " (a045e80ca9e5741ab3195032cea3a65423f9258a321172f99ed254f11e160786).", "", "```"]
    L += ["%s  %s" % (sha(p), p) for p in FILES]
    L += ["```", ""]
    with open(os.path.join(ROOT, "LOCK.md"), "w", newline="\n") as f:
        f.write("\n".join(L))
    print("\n".join(L))
