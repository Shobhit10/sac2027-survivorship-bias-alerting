"""C4 analysis (PROTOCOL_C4 §4 + amendments A1, A2).   python -B c4/analyse.py -> c4/results/*
Writes the evidence table (EVIDENCE.csv: one row per sampled rule; short derived facts and pinned URLs only, no rule
text) and C4_RESULTS.json; prints a summary."""
from __future__ import annotations

import os

import collections
import csv
import json
import pathlib
import random
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common_v2 as C  # noqa: E402
from common_v2 import S  # noqa: E402

OUT = pathlib.Path(os.environ.get("C4_OUT", HERE.parent.parent / "data" / "applicability" / "c4_results"))
CLASSES = ("supported", "contradicted", "unknown")
B = 10000


def load():
    smp = {r["sample_id"]: r for r in csv.DictReader(open(HERE / "sample.csv", encoding="utf-8"))}
    ev = {json.loads(l)["sample_id"]: json.loads(l) for l in open(HERE / "evidence.jsonl", encoding="utf-8") if l.strip()}
    sizes = json.loads((HERE / "sample_sizes.json").read_text(encoding="utf-8"))
    assert set(smp) == set(ev), set(smp) ^ set(ev)
    rows = []
    for sid in sorted(smp):
        notes = ev[sid].get("notes", "")
        rows.append({**smp[sid], **ev[sid], "weight": float(smp[sid]["weight"]), "caveat": ev[sid].get("caveat", ""),
                     "inspected": notes != "unknown-not-inspected" and "not inspected in A2" not in notes,
                     "phase": phase(notes)})
    return rows, sizes


def phase(notes):
    """Evidence phase (amendments A1, A2): pre-A1 web procedure; offline after A1 (re-checked in A2); A2 web."""
    if "offline (A1)" in notes:
        return "A1-offline+A2-recheck"
    if "A2 (paced web inspection)" in notes or "A2-resumed" in notes:
        return "A2-web"
    return "pre-A1-web"


def a1_state():
    """Classes as reported at the A1 state (16:47 IST output kept in results/EVIDENCE_A1.csv)."""
    p = OUT / "EVIDENCE_A1.csv"
    if not p.exists():
        return {}
    return {r["sample_id"]: ("unknown-not-inspected" if r["inspected"] == "no" else r["class"])
            for r in csv.DictReader(open(p, encoding="utf-8"))}


def wshare(rows, cls, sizes, field="cls"):
    N = sum(sizes.values())
    tot = 0.0
    for h, Nh in sizes.items():
        g = [r for r in rows if r["stratum"] == h]
        if g:
            tot += Nh / N * sum(r[field] in cls for r in g) / len(g)
    return tot


def cluster_boot(rows, stat, seed, B=B):
    rng = random.Random(seed)
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for r in rows:
        by[r["stratum"]][r["cluster"]].append(r)
    vals = []
    for _ in range(B):
        rep = []
        for h, cl in by.items():
            keys = list(cl)
            for _ in range(len(keys)):
                rep.extend(cl[keys[rng.randrange(len(keys))]])
        if rep:
            vals.append(stat(rep))
    vals.sort()
    return [vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))]]


def evidence_table(rows):
    R = C.rules()
    W = C.witnessed_keys()
    out = []
    for r in rows:
        rule = R[r["key"]]
        fams = sorted(set(re.findall(r"\b([a-zA-Z_:][a-zA-Z0-9_:]*)\s*(?:\{|\[)", rule["expr"])) -
                      {"by", "without", "on", "ignoring"})
        jobs = sorted(set(re.findall(r'\bjob\s*=~?\s*"([^"]*)"', rule["expr"])))
        camp, w = W[r["key"]]
        key = w.get("l3_instance") if isinstance(w.get("l3_instance"), dict) else {}
        out.append({
            "sample_id": r["sample_id"], "key": r["key"], "stratum": r["stratum"], "weight": f"{r['weight']:.4f}",
            "shape": r["shape"], "witness": r["witness"], "witness_group_labels": ",".join(sorted(k for k in key
                                                                                                  if k != "alertname")),
            "repo": r["repo"], "commit": r["sha"], "rule_path": r["path"], "rule_url": r["url"], "licence": r["licence"],
            "cluster": r["cluster"], "families": ";".join(fams)[:300], "job_matchers": ";".join(jobs)[:200],
            "tier": r["tier"], "config_refs": " || ".join(r["refs"]), "a_multiplicity": r["a"], "b_identity_labels": r["b"],
            "c_multi_source": r["c"], "d_loss_path": r["d"], "e_producer": r["e"], "class": r["cls"],
            "reason": r["reason"], "option": r["option"], "cluster_dependent": r["cluster_dependent"],
            "caveat": r["caveat"], "recording_rule": r["recording"], "inspected": "yes" if r["inspected"] else "no",
            "phase": r["phase"], "notes": r["notes"]})
    return out


def main():
    OUT.mkdir(exist_ok=True)
    rows, sz = load()
    sizes = sz["N_h"]
    N = sum(sizes.values())
    res = {"N_frame": N, "n": len(rows), "N_h": sizes, "n_h": sz["n_h"],
           "distinct_repos": len({r["repo"] for r in rows}), "distinct_clusters": len({r["cluster"] for r in rows})}
    cc = collections.Counter(r["cluster"] for r in rows)
    res["largest_cluster"] = cc.most_common(1)[0]
    res["counts"] = dict(collections.Counter(r["cls"] for r in rows))
    res["counts_by_stratum"] = {h: dict(collections.Counter(r["cls"] for r in rows if r["stratum"] == h)) for h in sizes}
    res["inspected_by_stratum"] = {h: sum(r["inspected"] for r in rows if r["stratum"] == h) for h in sizes}
    res["by_tier"] = {t: dict(collections.Counter(r["cls"] for r in rows if r["tier"] == t))
                      for t in ("B1", "B2", "B3", "none")}
    res["weighted"] = {}
    for i, c in enumerate(CLASSES):
        res["weighted"][c] = {
            "share": wshare(rows, {c}, sizes),
            "strat_boot95": list(S.strat_bootstrap(rows, lambda rep, c=c: wshare(rep, {c}, sizes), B=B, seed=4403)[:2]),
            "cluster_boot95": cluster_boot(rows, lambda rep, c=c: wshare(rep, {c}, sizes), seed=4404)}
    # others (S2-S5), N2 subgroup
    oth = {h: n for h, n in sizes.items() if h != "S1-N2"}
    ro = [r for r in rows if r["stratum"] != "S1-N2"]
    res["others_weighted"] = {c: {"share": wshare(ro, {c}, oth),
                                  "strat_boot95": list(S.strat_bootstrap(ro, lambda rep, c=c: wshare(rep, {c}, oth),
                                                                         B=B, seed=4403)[:2])} for c in CLASSES}
    n2 = [r for r in rows if r["stratum"] == "S1-N2"]
    res["N2"] = {"n": len(n2), "N": sizes["S1-N2"], "inspected": sum(r["inspected"] for r in n2)}
    for c in CLASSES:
        k = sum(r["cls"] == c for r in n2)
        res["N2"][c] = {"k": k, "share": k / len(n2), "cp95": list(S.clopper_pearson(k, len(n2))),
                        "cluster_boot95": cluster_boot(n2, lambda rep, c=c: sum(x["cls"] == c for x in rep) / len(rep),
                                                       seed=4404)}
    res["N2"]["by_witness"] = {wt: dict(collections.Counter(r["cls"] for r in n2 if r["witness"] == wt))
                               for wt in sorted({r["witness"] for r in n2})}
    # sensitivities
    res["option_supported_sensitivity"] = wshare(rows, {"supported"}, sizes) + \
        sum(sizes[h] / N * sum(r["cls"] == "contradicted" and r["option"] == "yes" for r in rows if r["stratum"] == h) /
            max(1, sum(r["stratum"] == h for r in rows)) for h in sizes)
    res["supported_excluding_cluster_dependent"] = sum(
        sizes[h] / N * sum(r["cls"] == "supported" and r["cluster_dependent"] != "yes" for r in rows if r["stratum"] == h)
        / max(1, sum(r["stratum"] == h for r in rows)) for h in sizes)
    res["by_stratum_cp95"] = {h: {c: {"k": sum(r["cls"] == c for r in rows if r["stratum"] == h),
                                      "n": sum(r["stratum"] == h for r in rows),
                                      "cp95": list(S.clopper_pearson(sum(r["cls"] == c for r in rows if r["stratum"] == h),
                                                                     sum(r["stratum"] == h for r in rows)))}
                                  for c in CLASSES} for h in sizes}
    # curated strata S4 + S5 were fully inspected under the original procedure (before amendment A1)
    cur = {h: sizes[h] for h in ("S4-mixins", "S5-kube-prometheus")}
    rc = [r for r in rows if r["stratum"] in cur]
    res["curated_S4_S5_fully_inspected"] = {
        "N": sum(cur.values()), "n": len(rc),
        **{c: {"share": wshare(rc, {c}, cur),
               "strat_boot95": list(S.strat_bootstrap(rc, lambda rep, c=c: wshare(rep, {c}, cur), B=B, seed=4403)[:2]),
               "cluster_boot95": cluster_boot(rc, lambda rep, c=c: wshare(rep, {c}, cur), seed=4404)} for c in CLASSES}}
    insp = [r for r in rows if r["inspected"]]
    res["inspected_only_descriptive"] = {
        "n": len(insp), "counts": dict(collections.Counter(r["cls"] for r in insp)),
        "by_stratum": {h: dict(collections.Counter(r["cls"] for r in insp if r["stratum"] == h)) for h in sizes},
        "note": "after amendment A2 every unit was inspected with the procedure (tree listing + up to 3-4 reads); "
                "units without a located configuration stay unknown"}
    res["supported_units"] = [r["sample_id"] for r in rows if r["cls"] == "supported"]
    res["supported_with_caveat"] = {r["sample_id"]: r["caveat"] for r in rows if r["cls"] == "supported" and r["caveat"]}
    res["supported_strict_sensitivity"] = {
        "definition": "supported excluding units with a caveat (scrape job outside the repository, unverified label) "
                      "or a cluster-size dependence",
        "share": sum(sizes[h] / N * sum(r["cls"] == "supported" and not r["caveat"] and r["cluster_dependent"] != "yes"
                                        for r in rows if r["stratum"] == h)
                     / max(1, sum(r["stratum"] == h for r in rows)) for h in sizes),
        "units": [r["sample_id"] for r in rows if r["cls"] == "supported" and not r["caveat"]
                  and r["cluster_dependent"] != "yes"]}
    E_PRODUCER = ("singleton", "cluster-view", "shard owner", "database view", "per-tenant", "per-app")
    res["contradicted_reasons"] = dict(collections.Counter(
        ("producer (e): singleton / cluster or API view / shard owner / shared-state view"
         if any(s in r["e"] for s in E_PRODUCER) else "multiplicity/identity (c)")
        for r in rows if r["cls"] == "contradicted"))

    def ureason(r):
        if not r["inspected"]:
            return "not inspected (budget)"
        if "leader" in r["e"]:
            return "leader-elected producer, standby emission not established"
        if r["tier"] == "none":
            return "no configuration for the rule's families in the repository"
        if r["tier"] == "B3":
            return "docs/code only; multiplicity user-defined or undocumented"
        return "configuration located but multiplicity, identity or loss path not fixed"
    res["unknown_reasons"] = dict(collections.Counter(ureason(r) for r in rows if r["cls"] == "unknown"))
    res["by_phase"] = {p: dict(collections.Counter(r["cls"] for r in rows if r["phase"] == p))
                       for p in ("pre-A1-web", "A1-offline+A2-recheck", "A2-web")}
    res["contradicted_reasons_by_phase"] = {p: dict(collections.Counter(
        ("producer (e)" if any(s in r["e"] for s in E_PRODUCER) else "multiplicity/identity (c)")
        for r in rows if r["cls"] == "contradicted" and r["phase"] == p))
        for p in ("pre-A1-web", "A1-offline+A2-recheck", "A2-web")}
    a1 = a1_state()
    if a1:
        res["transitions_from_A1_state"] = dict(sorted(collections.Counter(
            f"{a1[r['sample_id']]} -> {r['cls']}" for r in rows).items()))
        rc = [r for r in rows if r["phase"] == "A1-offline+A2-recheck"]
        res["A1_offline_recheck"] = {
            "n": len(rc), "class_changed": sum(a1[r["sample_id"]] != r["cls"] for r in rc),
            "concrete_deployment_evidence_added": sum("concrete deployment evidence" in r["notes"] for r in rc),
            "already_concrete_configuration": sum("already a concrete configuration" in r["notes"] for r in rc),
            "no_deployment_in_repository": sum("no operator deployment" in r["notes"] for r in rc),
            "classes": dict(collections.Counter(r["cls"] for r in rc))}
    res["others_weighted_cluster_boot95"] = {c: cluster_boot(ro, lambda rep, c=c: wshare(rep, {c}, oth), seed=4404)
                                             for c in CLASSES}
    ev = evidence_table(rows)
    with open(OUT / "EVIDENCE.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(ev[0].keys()))
        w.writeheader()
        w.writerows(ev)
    (OUT / "C4_RESULTS.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("counts", "counts_by_stratum", "inspected_by_stratum", "weighted", "N2",
                                          "others_weighted", "others_weighted_cluster_boot95",
                                          "option_supported_sensitivity", "supported_excluding_cluster_dependent",
                                          "supported_strict_sensitivity", "supported_with_caveat",
                                          "inspected_only_descriptive", "contradicted_reasons", "unknown_reasons",
                                          "by_phase", "contradicted_reasons_by_phase", "transitions_from_A1_state", "A1_offline_recheck",
                                          "by_tier", "distinct_repos", "distinct_clusters", "largest_cluster")
                      if k in res}, indent=1))


if __name__ == "__main__":
    main()
