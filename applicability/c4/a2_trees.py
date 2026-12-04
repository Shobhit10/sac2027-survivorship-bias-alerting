"""A2 step 1a: tree listings (one request per repository) for the uninspected GitHub units in sample order, then a
local candidate-file list per unit (no further requests).   python -B c4/a2_trees.py [--list-only]"""
from __future__ import annotations

import csv
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import webfetch as WF  # noqa: E402

CAND = re.compile(r"(prometheus[^/]*\.(ya?ml|j2)$|scrape|servicemonitor|podmonitor|docker-compose[^/]*\.ya?ml$|"
                  r"(^|/)compose[^/]*\.ya?ml$|values[^/]*\.ya?ml$|deployment[^/]*\.ya?ml$|statefulset|daemonset|"
                  r"kustomization\.ya?ml$|helmrelease|vmagent|vmservicescrape|vmpodscrape|alloy|\.river$|"
                  r"otel[^/]*collector[^/]*\.ya?ml$|agent[^/]*\.ya?ml$|hpa[^/]*\.ya?ml$|/k8s/.*\.ya?ml$|"
                  r"/kubernetes/.*\.ya?ml$|/manifests?/.*\.ya?ml$|/deploy[^/]*/.*\.ya?ml$|/helm/.*\.ya?ml$|"
                  r"/charts?/.*\.ya?ml$|nomad|\.hcl$|/templates/.*\.(ya?ml|j2|tpl)$|/roles/.*\.(ya?ml|j2)$|"
                  r"/infra/.*\.ya?ml$|/monitoring/.*\.ya?ml$|/observability/.*\.ya?ml$)", re.I)
SKIP = re.compile(r"(dashboard|grafana.*\.json|\.json$|alert|rules?\.ya?ml$|\.rules$|test|example|vendor/|"
                  r"node_modules|crd|CHANGELOG)", re.I)


def units():
    ev = {json.loads(l)["sample_id"]: json.loads(l) for l in open(HERE / "evidence.jsonl", encoding="utf-8")}
    out = []
    for r in csv.DictReader(open(HERE / "sample.csv", encoding="utf-8")):
        if ev[r["sample_id"]].get("notes") == "unknown-not-inspected" and r["source_family"] == "github":
            out.append(r)
    return out


def main():
    us = units()
    seen = []
    for u in us:
        if (u["repo"], u["sha"]) not in seen:
            seen.append((u["repo"], u["sha"]))
    if "--list-only" not in sys.argv:
        for repo, sha in seen:
            t = WF.tree(repo, sha, "A2-P1 tree")
            print(repo, None if t is None else len(t["paths"]), flush=True)
    for u in us:
        f = WF.SCR / "trees" / (u["repo"].replace("/", "__") + f"@{u['sha']}.json")
        if not f.exists():
            print(u["sample_id"], "NO TREE")
            continue
        t = json.loads(f.read_text(encoding="utf-8"))
        c = [p for p, s in t["paths"] if CAND.search("/" + p) and not SKIP.search(p) and s < 300_000]
        print(f"{u['sample_id']} {u['repo']} ({len(t['paths'])} files{', TRUNCATED' if t['truncated'] else ''}) "
              f"rule={u['path']}")
        for p in c[:25]:
            print("    ", p)
        if len(c) > 25:
            print(f"     ... {len(c) - 25} more")


if __name__ == "__main__":
    main()
