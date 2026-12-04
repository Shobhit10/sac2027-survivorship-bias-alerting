"""C4 evidence helper: list a sampled rule's repository at its pinned commit, fetch candidate configuration files into
_scratch/ (deleted at the end) and print compact line-numbered matches for the analyst (PROTOCOL_C4 §3 B1).
    python -B c4/inspect_repo.py <key|sample_id> [extra_regex ...]
Prints only; the analyst records facts in c4/evidence.csv."""
from __future__ import annotations

import csv
import json
import pathlib
import re
import subprocess
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common_v2 as C  # noqa: E402

SCR = HERE.parent / "_scratch"
CAND = re.compile(r"(prometheus[^/]*\.ya?ml$|scrape|servicemonitor|podmonitor|probe[^/]*\.ya?ml$|values[^/]*\.ya?ml$|"
                  r"docker-compose[^/]*\.ya?ml$|compose[^/]*\.ya?ml$|deployment[^/]*\.ya?ml$|statefulset|daemonset|"
                  r"\.jsonnet$|\.libsonnet$|agent[^/]*\.ya?ml$|alloy|\.river$|otel[^/]*\.ya?ml$|collector[^/]*\.ya?ml$|"
                  r"kustomization\.ya?ml$|helmrelease|hpa[^/]*\.ya?ml$|vmagent|vmservicescrape|vmpodscrape|"
                  r"/manifests?/[^/]*\.ya?ml$|/k8s/[^/]*\.ya?ml$|/kubernetes/.*\.ya?ml$|/deploy/.*\.ya?ml$|/charts?/.*\.ya?ml$|"
                  r"/helm/.*\.ya?ml$|/infra/.*\.ya?ml$|/monitoring/.*\.ya?ml$|/observability/.*\.ya?ml$|"
                  r"\.tf$|ansible|/roles/.*\.(ya?ml|j2)$)", re.I)


def gh_json(path):
    p = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    if p.returncode:
        raise RuntimeError(p.stderr[:200])
    return json.loads(p.stdout)


def tree(repo, sha):
    f = SCR / "trees" / (repo.replace("/", "__") + f"@{sha}.json")
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        t = gh_json(f"repos/{repo}/git/trees/{sha}?recursive=1")
        f.write_text(json.dumps([(x["path"], x.get("size", 0)) for x in t["tree"] if x["type"] == "blob"]),
                     encoding="utf-8")
    return json.loads(f.read_text(encoding="utf-8"))


def fetch(repo, sha, path):
    f = SCR / "repos" / repo.replace("/", "__") / sha[:12] / path
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://raw.githubusercontent.com/{repo}/{sha}/{urllib.request.quote(path)}"
        with urllib.request.urlopen(url, timeout=60) as r:
            f.write_bytes(r.read())
    return f.read_text(encoding="utf-8", errors="replace")


def rule_terms(rule):
    e = rule["expr"]
    fams = sorted(set(re.findall(r"\b([a-zA-Z_:][a-zA-Z0-9_:]*)\s*(?:\{|\[)", e)) - {"by", "without", "on", "ignoring"})
    jobs = re.findall(r'\bjob\s*=~?\s*"([^"]*)"', e)
    return fams, jobs


def main():
    arg = sys.argv[1]
    extra = sys.argv[2:]
    R = C.rules()
    key = arg
    if not arg.startswith(("github/", "pilot/", "pilot_mixins/")):
        for f in ("sample.csv", "pilot.csv"):
            p = HERE / f
            if p.exists():
                for r in csv.DictReader(open(p, encoding="utf-8")):
                    if r.get("sample_id") == arg:
                        key = r["key"]
    rule = R[key]
    repo, sha = rule["source_repo"], rule["commit_sha"]
    fams, jobs = rule_terms(rule)
    print(f"# {key} {repo}@{sha[:12]} {rule['file_path']}\n# families {fams}\n# jobs {jobs}")
    paths = tree(repo, sha)
    cands = [(p, s) for p, s in paths if CAND.search("/" + p) and s < 400_000]
    print(f"# tree {len(paths)} files; {len(cands)} candidate config files")
    stems = set()
    for f in fams:
        stems.add(f)
        m = re.match(r"([a-z]+)_", f)
        if m and len(m.group(1)) > 2:
            stems.add(m.group(1) + "_")
    pats = [re.escape(j) for j in jobs if j and not re.search(r"[.*|()]", j)] + \
           [re.escape(s) for s in sorted(stems)] + \
           [r"job_name", r"\breplicas\b", r"\bscale\b", r"kind:\s*(DaemonSet|Deployment|StatefulSet|ServiceMonitor|"
            r"PodMonitor|Probe|ScrapeConfig|VMServiceScrape|VMPodScrape|VMNodeScrape|HorizontalPodAutoscaler)",
            r"sample_limit", r"honor_labels", r"target_label:\s*instance", r"targets:", r"static_configs",
            r"kubernetes_sd_configs", r"minReplicas"] + extra
    rx = re.compile("|".join(f"(?:{p})" for p in pats))
    shown = 0
    for p, s in cands[:120]:
        try:
            txt = fetch(repo, sha, p)
        except Exception as ex:  # noqa: BLE001
            print(f"## {p}: fetch failed {ex}")
            continue
        hits = [(i + 1, l.strip()[:150]) for i, l in enumerate(txt.splitlines()) if rx.search(l)]
        rel = [h for h in hits if any(re.search(re.escape(t), h[1]) for t in list(stems) + jobs + extra if t)]
        if re.search(r"dashboard|grafana.*\.json|\.json$", p, re.I):
            continue
        if not rel and not re.search(r"prometheus|scrape|monitor|compose", p, re.I):
            continue
        print(f"## {p} ({s} B, {len(hits)} hits)")
        for ln, l in hits[:25]:
            print(f"  {ln}: {l}")
        shown += 1
    print(f"# shown {shown} files")


if __name__ == "__main__":
    main()
