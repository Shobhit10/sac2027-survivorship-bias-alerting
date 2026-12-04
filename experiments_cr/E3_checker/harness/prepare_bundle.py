"""Prepare the E3 rule bundle (PROTOCOL.md Section 3): one JSON line per rule with everything the pod needs.

For each rule: the alert record (expr, for, keep_firing_for, labels, provenance), its recording-rule dependencies
resolved recursively by the corpus convention, and the parse information of the official Prometheus parser
(selx) for the alert and every resolved recording rule. The pod then needs neither the corpus files nor Go.

Recording-rule lookup (re-implemented for E3 from the convention stated in the protocol): a metric name read by
a rule is looked up among the recording rules of the same corpus with the same source_key and source_repo and
(1) the same file_path, else (2) the same directory, else (3) anywhere in the same repository; the first level
with a definition wins. More than one distinct expression at that level (compared by the parser's canonical
form) -> ambiguous. Not found and the name contains ':' -> undefined; not found otherwise -> raw metric.
Dependencies of a recording rule are resolved from that recording rule's own file (recursive, cycle-checked).
No exclusion decision is taken here; run_e3.py applies Section 3 to the bundle.

Usage:
  python prepare_bundle.py --sample ..\\sample\\E3_SAMPLE.csv --selx selx\\selx.exe --out bundle_e3.jsonl
  python prepare_bundle.py --specs specs.jsonl --selx selx\\selx.exe --out bundle.jsonl   (synthetic rules)
"""
import argparse
import csv
import json
import os
import posixpath
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
E3 = os.path.dirname(HERE)
PAPER = os.path.abspath(os.path.join(E3, "..", ".."))
CORPUS = os.path.join(PAPER, "corpus")
BUNDLE_VERSION = "e3-bundle-1"


def selx_parse(selx, exprs):
    """Parse a list of expressions with selx (one process); returns the list of outputs in order."""
    if not exprs:
        return []
    payload = "".join(json.dumps({"id": i, "expr": e}) + "\n" for i, e in enumerate(exprs))
    p = subprocess.run([selx], input=payload.encode("utf-8"), capture_output=True, timeout=600)
    if p.returncode != 0:
        raise RuntimeError("selx failed: " + p.stderr.decode("utf-8", "replace"))
    outs = [json.loads(line) for line in p.stdout.decode("utf-8").splitlines() if line.strip()]
    if len(outs) != len(exprs) or any(o["id"] != i for i, o in enumerate(outs)):
        raise RuntimeError("selx output does not match its input")
    for o in outs:
        o.pop("id", None)
    return outs


def selx_version(selx):
    p = subprocess.run([selx, "--version"], capture_output=True, text=True, timeout=60)
    return p.stdout.strip()


def names_read(sx):
    """Metric names a parsed expression reads (selector names or __name__ equality matchers)."""
    out = []
    for s in sx.get("selectors", []):
        n = s.get("name") or next((m["value"] for m in s["matchers"]
                                   if m["name"] == "__name__" and m["type"] == "="), None)
        if n and n not in out:
            out.append(n)
    return out


def norm_expr(expr, sx):
    return sx["canonical"] if sx.get("ok") else " ".join(expr.split())


class RecordingIndex:
    def __init__(self, records, parsed):
        self.by_name = {}
        for r, sx in zip(records, parsed):
            r = dict(r)
            r["_selx"] = sx
            self.by_name.setdefault(r["record"], []).append(r)

    def lookup(self, name, prov):
        defs = self.by_name.get(name, [])
        skey, repo, fpath = prov
        same_repo = [d for d in defs if d.get("source_key") == skey and d.get("source_repo") == repo]
        l1 = [d for d in same_repo if d.get("file_path") == fpath]
        if l1:
            return 1, l1
        dname = posixpath.dirname(fpath or "")
        l2 = [d for d in same_repo if posixpath.dirname(d.get("file_path") or "") == dname]
        if l2:
            return 2, l2
        if same_repo:
            return 3, same_repo
        return None, []


def resolve(alert_sx, prov, index):
    """Recursive resolution. Returns (recording_rules in dependency order, resolution dict)."""
    res = {"status": "ok", "undefined": [], "ambiguous": [], "cycle": [], "regex_name_selectors": 0}
    ordered, done = [], {}

    def visit(sx, prov, stack):
        res["regex_name_selectors"] += sum(1 for s in sx.get("selectors", []) if not s.get("name") and not any(
            m["name"] == "__name__" and m["type"] == "=" for m in s["matchers"]))
        for name in names_read(sx):
            level, defs = index.lookup(name, prov) if index else (None, [])
            if not defs:
                if ":" in name and name not in res["undefined"]:
                    res["undefined"].append(name)
                continue
            key = (name, tuple(sorted(str(d.get("rule_id")) for d in defs)))
            if name in stack:
                if name not in res["cycle"]:
                    res["cycle"].append(name)
                continue
            if key in done:
                continue
            distinct = {}
            for d in sorted(defs, key=lambda d: (d.get("file_path") or "", d.get("rule_id") or "")):
                ne = norm_expr(d["expr"], d["_selx"])
                lab = json.dumps(d.get("labels") or {}, sort_keys=True)
                distinct.setdefault(ne, {}).setdefault(lab, d)
            if len(distinct) > 1:
                if name not in res["ambiguous"]:
                    res["ambiguous"].append(name)
                done[key] = True
                continue
            done[key] = True
            for d in next(iter(distinct.values())).values():
                visit(d["_selx"], (d.get("source_key"), d.get("source_repo"), d.get("file_path")), stack | {name})
                ordered.append({"record": d["record"], "expr": d["expr"], "labels": d.get("labels") or {},
                                "rule_id": d.get("rule_id"), "source_key": d.get("source_key"),
                                "source_repo": d.get("source_repo"), "file_path": d.get("file_path"),
                                "level": level, "selx": d["_selx"]})

    visit(alert_sx, prov, frozenset())
    # a definition may be reached twice through different paths: keep its first (dependency-first) position
    seen, uniq = set(), []
    for rr in ordered:
        k = (rr["record"], rr["rule_id"])
        if k not in seen:
            seen.add(k)
            uniq.append(rr)
    for k in ("undefined", "ambiguous", "cycle"):
        if res[k]:
            res["status"] = k
            break
    return uniq, res


def build_records(specs, selx, corpus_root=CORPUS):
    """specs: dicts with rule_id, corpus (or None), expr, for_seconds, keep_firing_for, labels, provenance,
    optional unit_id/stratum/key. Corpus rules are resolved against corpus/<corpus>/recording_rules.jsonl."""
    corpora = sorted({s["corpus"] for s in specs if s.get("corpus")})
    indexes = {}
    for c in corpora:
        path = os.path.join(corpus_root, c, "recording_rules.jsonl")
        with open(path, encoding="utf-8") as f:
            recs = [json.loads(line) for line in f if line.strip()]
        indexes[c] = RecordingIndex(recs, selx_parse(selx, [r["expr"] for r in recs]))
    alert_sx = selx_parse(selx, [s["expr"] for s in specs])
    version = selx_version(selx)
    out = []
    for s, sx in zip(specs, alert_sx):
        prov = (s.get("source_key"), s.get("source_repo"), s.get("file_path"))
        rrs, res = resolve(sx, prov, indexes.get(s.get("corpus")))
        out.append({"bundle_version": BUNDLE_VERSION, "selx_version": version,
                    "rule_id": s["rule_id"], "key": s.get("key", f"{s.get('corpus')}/{s['rule_id']}"),
                    "corpus": s.get("corpus"), "unit_id": s.get("unit_id"), "stratum": s.get("stratum"),
                    "alert": {"expr": s["expr"], "for_seconds": s.get("for_seconds"), "for": s.get("for"),
                              "keep_firing_for": s.get("keep_firing_for"), "labels": s.get("labels") or {},
                              "alert_name": s.get("alert_name"), "source_key": prov[0], "source_repo": prov[1],
                              "file_path": prov[2]},
                    "selx": sx, "recording_rules": rrs, "resolution": res})
    return out


def specs_from_sample(sample_csv):
    csv.field_size_limit(10 ** 8)
    with open(sample_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    need = {}
    for r in rows:
        need.setdefault(r["corpus"], set()).add(r["rule_id"])
    found = {}
    for c, ids in need.items():
        with open(os.path.join(CORPUS, c, "rules.jsonl"), encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if rec["rule_id"] in ids:
                    found[(c, rec["rule_id"])] = rec
    specs = []
    for r in rows:
        rec = found[(r["corpus"], r["rule_id"])]
        specs.append({"rule_id": r["rule_id"], "corpus": r["corpus"], "key": r["key"], "unit_id": r["unit_id"],
                      "stratum": r["stratum"], "expr": rec["expr"], "for_seconds": rec.get("for_seconds"),
                      "for": rec.get("for"), "keep_firing_for": rec.get("keep_firing_for"),
                      "labels": rec.get("labels") or {}, "alert_name": rec.get("alert_name"),
                      "source_key": rec.get("source_key"), "source_repo": rec.get("source_repo"),
                      "file_path": rec.get("file_path")})
    return specs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", help="E3_SAMPLE.csv (corpus rules)")
    ap.add_argument("--specs", help="JSONL of synthetic rule specs (no corpus lookup unless 'corpus' is set)")
    ap.add_argument("--selx", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if bool(a.sample) == bool(a.specs):
        ap.error("give exactly one of --sample / --specs")
    if a.sample:
        specs = specs_from_sample(a.sample)
    else:
        with open(a.specs, encoding="utf-8") as f:
            specs = [json.loads(line) for line in f if line.strip()]
    recs = build_records(specs, a.selx)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    # Deliberately no summary of parse/resolution outcomes (sample rules are not inspected before the lock).
    print(f"wrote {len(recs)} records to {a.out} ({os.path.getsize(a.out)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
