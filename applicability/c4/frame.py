"""C4 sampling frame: v1.6.1-default L3 rules with a replayed promtool witness (1,802), strata, and public accessibility of
each (repository, commit). PROTOCOL_C4.md §2.   python -B c4/frame.py  -> c4/frame.csv, c4/frame_summary.json
Accessibility uses the GitHub REST API via the authenticated `gh` CLI (public repositories only; read-only)."""
from __future__ import annotations

import collections
import csv
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common_v2 as C  # noqa: E402

CACHE = HERE / "access_cache.json"


def accessible(repo, sha, cache):
    k = f"{repo}@{sha}"
    if k not in cache:
        p = subprocess.run(["gh", "api", f"repos/{repo}/commits/{sha}", "--jq", ".sha"], capture_output=True, text=True)
        cache[k] = {"ok": p.returncode == 0 and p.stdout.strip() == sha,
                    "err": None if p.returncode == 0 else (p.stderr.strip()[:160] or "error")}
        if p.returncode != 0 and ("connection" in (p.stderr or "").lower() or "timeout" in (p.stderr or "").lower()):
            del cache[k]  # transient; retried next run
            return None
    return cache[k]["ok"]


def main():
    R, U, W, N2 = C.rules(), C.union_v161(), C.witnessed_keys(), C.n2_keys()
    fam = C.families()
    src = C.mixin_licences()
    mix = {m["mixin"]: m for m in src["mixins"]}
    lic_up = src.get("upstream_repo_licences") or {}
    rows = []
    for k, u in U.items():
        if u["level"] != "L3" or k not in W:
            continue
        r = R[k]
        camp, w = W[k]
        fam_src = C.family_of_source(r)
        if k in N2:
            stratum = "S1-N2"
        else:
            stratum = {"github": "S2-github", "awesome-prometheus-alerts": "S3-apa", "monitoring-mixins": "S4-mixins",
                       "kube-prometheus": "S5-kube-prometheus"}[fam_src]
        upstream, lic = "", None
        if fam_src == "monitoring-mixins":
            m = mix.get(r.get("mixin") or "")
            if m:
                upstream = f"{m.get('upstream_repo')}/{m.get('upstream_subdir') or ''}"
                v = lic_up.get(m.get("upstream_repo") or "")
                lic = (v.get("spdx_id") or "none") if isinstance(v, dict) else v
        elif fam_src == "awesome-prometheus-alerts":
            upstream = r.get("group_name", "")
            lic = "CC-BY-4.0"
        elif fam_src == "kube-prometheus":
            lic = "Apache-2.0"
        else:
            lic = r.get("licence") or "none"
        rows.append({"key": k, "stratum": stratum, "shape": C.shape(r["expr"]), "witness": camp,
                     "source_family": fam_src, "repo": r["source_repo"], "sha": r["commit_sha"], "path": r["file_path"],
                     "url": r["source_url"], "licence": lic, "upstream": upstream,
                     "cluster": fam[k]["subsource"], "alert": r.get("alert_name")})
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    pairs = sorted({(x["repo"], x["sha"]) for x in rows})
    for i, (repo, sha) in enumerate(pairs):
        accessible(repo, sha, cache)
        if i % 50 == 0:
            CACHE.write_text(json.dumps(cache, indent=0), encoding="utf-8")
            print(i, len(pairs), flush=True)
    CACHE.write_text(json.dumps(cache, indent=0), encoding="utf-8")
    for x in rows:
        a = cache.get(f"{x['repo']}@{x['sha']}")
        x["accessible"] = "unknown" if a is None else ("yes" if a["ok"] else "no")
    rows.sort(key=lambda x: x["key"])
    with open(HERE / "frame.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    summ = {"n": len(rows), "by_stratum": dict(collections.Counter(x["stratum"] for x in rows)),
            "by_stratum_shape": {f"{a}|{b}": n for (a, b), n in sorted(collections.Counter(
                (x["stratum"], x["shape"]) for x in rows).items())},
            "by_witness": dict(collections.Counter(x["witness"] for x in rows)),
            "accessible": dict(collections.Counter(x["accessible"] for x in rows)),
            "repo_commit_pairs": len(pairs), "clusters": len({x["cluster"] for x in rows})}
    (HERE / "frame_summary.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
