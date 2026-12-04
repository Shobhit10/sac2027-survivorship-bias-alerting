#!/usr/bin/env python3
"""Re-fetch the rule text withheld from this repository and restore the frozen corpora byte-for-byte.

Rules whose source licence is unclear or copyleft (corpus/LICENCES.md) ship as provenance only: the text fields
are null, `text_withheld` is true and `orig_line_sha256` is the SHA-256 of the original JSONL line. This script

  1. downloads each needed source file at its pinned commit (raw.githubusercontent.com; read-only, no token),
  2. checks its git blob SHA-1 against the frozen provenance (`github/files.jsonl`, `pilot_mixins/sources.json`),
  3. re-extracts the rules with the frozen corpus scripts (`github/scripts/build_github.py::parse_file`,
     `pilot/scripts/build_corpus.py::build_prom_style` + `pilot_mixins/scripts/build_mixins.py::with_mixin`),
  4. restores every withheld line and checks it against `orig_line_sha256`, then checks each restored file
     against the corpus' frozen MANIFEST.sha256,
  5. with --evalset, restores the withheld cells of evalset/CODING_SHEET_v1.csv and checks the sheet's hash,
     then the copies of those cells in evalset/ai_annotation/*.csv (ai_annotation/WITHHELD_CELLS.tsv).

Usage, from the repository root after `python corpus/unpack_corpus.py` (it rewrites the unpacked *.jsonl files):

    python corpus/refetch_corpus.py --corpus all                 # all withheld rule records (6,043)
    python corpus/refetch_corpus.py --corpus github --limit 20   # quick check, 20 files

(--evalset restores an earlier evaluation sheet that this repository does not include.)

Files that are no longer downloadable are reported (the rules stay withheld); nothing is guessed.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import importlib
import io
import json
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent            # corpus/
GH, MX = HERE / "github", HERE / "pilot_mixins"
UA = "sac2027-survivorship-refetch/1.0"


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def git_blob_sha1(b: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def read_jsonl(p: Path):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def fetch(url: str, retries=4, timeout=60) -> bytes:
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 ** i)
    raise RuntimeError(f"{url}: {err}")


def get_file(dest: Path, url: str, blob: str, raw_from: Path | None, rel: str):
    """Return the verified bytes of one source file (cached in dest)."""
    if dest.exists() and git_blob_sha1(dest.read_bytes()) == blob:
        return dest.read_bytes(), "cached"
    if raw_from is not None and (raw_from / rel).exists():
        b, how = (raw_from / rel).read_bytes(), "local"
    else:
        b, how = fetch(url), "downloaded"
    if git_blob_sha1(b) != blob:
        raise RuntimeError(f"blob SHA-1 mismatch for {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b)
    return b, how


def withheld_rows():
    with open(HERE / "WITHHELD_RULES.tsv", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def import_scripts(d: Path, *mods):
    for m in ("_pilot", "build_github", "build_mixins"):
        sys.modules.pop(m, None)
    sys.path.insert(0, str(d))
    try:
        return [importlib.import_module(m) for m in mods]
    finally:
        sys.path.remove(str(d))


def restore_file(path: Path, parsed: dict):
    out, st = [], {"restored": 0, "missing": 0, "mismatch": 0, "withheld_before": 0}
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.readlines()
    for line in lines:
        if not line.strip():
            out.append(line)
            continue
        d = json.loads(line)
        if not d.get("text_withheld"):
            out.append(line)
            continue
        st["withheld_before"] += 1
        p = parsed.get(d["rule_id"])
        if p is None:
            st["missing"] += 1
            out.append(line)
            continue
        for f in d["withheld_fields"]:
            d[f] = p.get(f)
        orig = d.pop("orig_line_sha256")
        d.pop("text_withheld")
        d.pop("withheld_fields")
        new = json.dumps(d, ensure_ascii=False) + "\n"
        if sha256(new.encode("utf-8")) != orig:
            st["mismatch"] += 1
            out.append(line)
            continue
        st["restored"] += 1
        out.append(new)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.writelines(out)
    return st


def manifest_check(cdir: Path, names):
    want = {}
    for line in (cdir / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        if "  " in line:
            h, f = line.split("  ", 1)
            want[f.strip()] = h
    return {n: (sha256((cdir / n).read_bytes()) == want.get(n)) for n in names}


def run_pool(jobs, workers):
    res, errs = {}, []
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn): key for key, fn in jobs}
        for f in cf.as_completed(futs):
            try:
                res[futs[f]] = f.result()
            except Exception as e:  # noqa: BLE001
                errs.append((futs[f], str(e)))
    return res, errs


def restore_github(rows, limit, workers, raw_from):
    files = {(f["repo"], f["path"]): f for f in read_jsonl(GH / "files.jsonl")}
    need = sorted({(r["repo"], r["file_path"]) for r in rows if r["corpus"] == "github"})
    if limit:
        need = need[:limit]
    jobs = []
    for key in need:
        f = files[key]
        url = (f"https://raw.githubusercontent.com/{f['repo']}/{f['commit_sha']}/"
               f"{urllib.parse.quote(f['path'])}")
        jobs.append((key, lambda f=f, url=url: get_file(GH / f["raw_file"], url, f["blob_sha"], raw_from,
                                                        f["raw_file"])))
    got, errs = run_pool(jobs, workers)
    (bg,) = import_scripts(GH / "scripts", "build_github")
    parsed = {}
    for key, (b, _) in got.items():
        f = files[key]
        text = b.decode("utf-8", errors="replace").lstrip("\ufeff")
        _st, _d, alerts, records, _i = bg.parse_file(f, text)
        parsed.update({x["rule_id"]: x for x in alerts + records})
    how = {}
    for b, h in got.values():
        how[h] = how.get(h, 0) + 1
    return parsed, errs, len(need), how


def restore_mixins(rows, limit, workers, raw_from):
    src = json.loads((MX / "sources.json").read_text(encoding="utf-8"))
    entry = src["sources"][0]
    finfo = {f["path"]: f for f in entry["files"]}
    need = sorted({r["file_path"] for r in rows if r["corpus"] == "pilot_mixins"})
    if limit:
        need = need[:limit]
    raw_dir = MX / entry["raw_dir"]
    jobs = [(p, lambda p=p: get_file(raw_dir / p, finfo[p]["url"], finfo[p]["git_blob_sha"], raw_from,
                                     f"{entry['raw_dir']}/{p}")) for p in need]
    got, errs = run_pool(jobs, workers)
    for p, (b, _) in got.items():
        if sha256(b) != finfo[p]["sha256"]:
            errs.append((p, "sha256 mismatch"))
    bm, = import_scripts(MX / "scripts", "build_mixins")
    bc = sys.modules["build_corpus"]
    alerts, records, warnings = [], [], []
    ok_paths = [p for p in need if p in got]
    bc.build_prom_style(dict(entry, paths=ok_paths), raw_dir, alerts, records, warnings)
    parsed = {x["rule_id"]: x for x in [bm.with_mixin(a) for a in alerts] + [bm.with_mixin(r) for r in records]}
    how = {}
    for b, h in got.values():
        how[h] = how.get(h, 0) + 1
    return parsed, errs, len(need), how


def ws(s):
    return re.sub(r"\s+", " ", s).strip()


def restore_evalset():
    sheet = HERE / "evalset" / "CODING_SHEET_v1.csv"
    text = sheet.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    rows = list(csv.reader(io.StringIO(text, newline="")))
    hdr = rows[0]
    ix = {h: i for i, h in enumerate(hdr)}
    with open(HERE / "evalset" / "WITHHELD_CELLS.tsv", encoding="utf-8", newline="") as fh:
        cells = {}
        for c in csv.DictReader(fh, delimiter="\t"):
            cells.setdefault(c["sample_id"], {})[c["column"]] = c["sha256_of_original_cell"]
    corp, groups = {}, {}
    for c in ("pilot", "pilot_mixins", "github"):
        for d in read_jsonl(HERE / c / "rules.jsonl"):
            repo = d.get("repo") or d.get("source_repo")
            corp.setdefault((d["file_path"], d.get("group_name") or "", d["alert_name"]), []).append(d)
            groups.setdefault((c, repo, d["file_path"], d.get("group_name") or ""), []).append(d)

    def h(s):
        return sha256(s.encode("utf-8"))
    done, fail = 0, []
    for r in rows[1:]:
        sid = r[0]
        if sid not in cells:
            continue
        want = cells[sid]
        cands = [d for d in corp.get((r[ix["file_path"]], r[ix["group"]], r[ix["alert"]]), [])
                 if not d.get("text_withheld")]
        if r[ix["repo"]]:
            cands = [d for d in cands if (d.get("repo") or d.get("source_repo")) == r[ix["repo"]]] or cands
        found, why = None, "expr not restored (source rule still withheld?)"
        for pick in cands:
            if h(ws(pick["expr"])) != want["expr"]:
                continue
            lab = json.dumps(pick["labels"], ensure_ascii=False)
            if h(lab) != want["labels"]:
                why = "labels hash mismatch"
                continue
            c = "pilot" if pick["source_key"] in ("kube-prometheus", "awesome-prometheus-alerts") else \
                "pilot_mixins" if pick["source_key"] == "monitoring-mixins-site" else "github"
            grp = groups[(c, pick.get("repo") or pick.get("source_repo"), pick["file_path"],
                          pick.get("group_name") or "")]
            if any(x.get("expr") is None for x in grp):
                why = "a rule of the same group is still withheld"
                continue
            for others in ([x for x in grp if x["rule_id"] != pick["rule_id"]],
                           [x for x in grp if not (x["alert_name"] == pick["alert_name"]
                                                   and ws(x["expr"]) == ws(pick["expr"]))]):
                cand = " || ".join(f"{x['alert_name']}: {ws(x['expr'])[:160]}" for x in others[:12])
                if h(cand) == want["group_rules_context"]:
                    found = (pick, lab, cand)
                    break
            if found:
                break
            why = "group_rules_context hash mismatch"
        if not found:
            fail.append((sid, why))
            continue
        pick, lab, ctx = found
        r[ix["expr"]], r[ix["labels"]], r[ix["group_rules_context"]] = ws(pick["expr"]), lab, ctx
        done += 1
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator=nl).writerows(rows)
    sheet.write_bytes(buf.getvalue().encode("utf-8"))
    commit = (HERE / "evalset" / "HIDDEN_KEY_COMMITMENT.txt").read_text(encoding="utf-8")
    m = re.search(r"unredacted CODING_SHEET_v1\.csv: ([0-9a-f]{64})", commit)
    full = m and sha256(sheet.read_bytes()) == m.group(1)
    return done, fail, bool(full)


def restore_ai_annotation():
    """The withheld cells of evalset/ai_annotation/*.csv are copies (verbatim, whitespace-normalised or cut to the
    first 400 characters) of the coding-sheet cells of the same sample; restore them from the restored sheet and
    check each SHA-256."""
    tsv = HERE / "evalset" / "ai_annotation" / "WITHHELD_CELLS.tsv"
    if not tsv.exists():
        return 0, []
    with open(HERE / "evalset" / "CODING_SHEET_v1.csv", encoding="utf-8", newline="") as fh:
        sheet = {r["sample_id"]: r for r in csv.DictReader(fh)}
    want = {}
    with open(tsv, encoding="utf-8", newline="") as fh:
        for c in csv.DictReader(fh, delimiter="\t"):
            want.setdefault(c["file"], {})[(c["sample_id"], c["column"])] = c["sha256_of_original_cell"]
    done, fail = 0, []
    for f, cells in want.items():
        p = HERE / "evalset" / "ai_annotation" / f
        text = p.read_bytes().decode("utf-8")
        nl = "\r\n" if "\r\n" in text else "\n"
        rows = list(csv.reader(io.StringIO(text, newline="")))
        ix = {h: i for i, h in enumerate(rows[0])}
        for r in rows[1:]:
            for col in ("expr", "labels", "group_rules_context"):
                k = (r[ix["sample_id"]], col)
                if k not in cells:
                    continue
                v = sheet.get(k[0], {}).get(col) or ""
                hit = next((x for x in (v, ws(v), v[:400], ws(v)[:400]) if sha256(x.encode("utf-8")) == cells[k]),
                           None)
                if hit is None:
                    fail.append((f"{f}:{k[0]}:{col}", "cell not derivable from the restored coding sheet"))
                    continue
                r[ix[col]] = hit
                done += 1
        buf = io.StringIO(newline="")
        csv.writer(buf, lineterminator=nl).writerows(rows)
        p.write_bytes(buf.getvalue().encode("utf-8"))
    return done, fail


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", choices=["github", "pilot_mixins", "all"], default="all")
    ap.add_argument("--limit", type=int, default=0, help="only the first N source files per corpus (testing)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--raw-from", default=None, help="directory holding <corpus>/raw/... copies (offline use)")
    ap.add_argument("--evalset", action="store_true", help="also restore the withheld cells of the coding sheet")
    a = ap.parse_args(argv)
    rows = withheld_rows()
    ok = True
    t0 = time.time()
    for c, fn in (("github", restore_github), ("pilot_mixins", restore_mixins)):
        if a.corpus not in (c, "all"):
            continue
        rf = Path(a.raw_from) / c if a.raw_from else None
        parsed, errs, nfiles, how = fn(rows, a.limit, a.workers, rf)
        print(f"[{c}] source files: {nfiles} ({', '.join(f'{k} {v}' for k, v in sorted(how.items()))}); "
              f"rules re-extracted: {len(parsed)}; fetch/verify errors: {len(errs)}")
        for k, e in errs[:10]:
            print(f"   error: {k}: {e}")
        names = []
        for fname in ("rules.jsonl", "recording_rules.jsonl"):
            st = restore_file(HERE / c / fname, parsed)
            names.append(fname)
            print(f"   {fname}: restored {st['restored']}/{st['withheld_before']} withheld lines "
                  f"(missing {st['missing']}, hash mismatch {st['mismatch']})")
            ok &= st["mismatch"] == 0
        if not a.limit and not errs:
            mc = manifest_check(HERE / c, names)
            print("   frozen MANIFEST.sha256: " + ", ".join(f"{n} {'OK' if v else 'DIFFERS'}" for n, v in mc.items()))
            ok &= all(mc.values())
    if a.evalset:
        done, fail, full = restore_evalset()
        print(f"[evalset] rows restored: {done}; failures: {len(fail)}; sheet equals the frozen original: {full}")
        for sid, why in fail[:10]:
            print(f"   {sid}: {why}")
        ok &= not fail
        if not fail:
            done, fail = restore_ai_annotation()
            print(f"[evalset] ai_annotation cells restored: {done}; failures: {len(fail)}")
            for sid, why in fail[:10]:
                print(f"   {sid}: {why}")
            ok &= not fail
    print(f"done in {time.time() - t0:.0f} s; {'OK' if ok else 'INCOMPLETE (see above)'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
