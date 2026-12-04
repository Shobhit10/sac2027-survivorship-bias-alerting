"""CLI for checker v0 (v1.6.1: contract (iii) with ownership from actual job values is the default, results carry
the `assurance` field; --contract def restores the v1.0-v1.5 default, --contract exp-v16 the v1.6 inference).

Examples (from checker/v16):
    python run_checker.py                                   # pilot corpus, default paths
    python run_checker.py --rules ..\\corpus\\pilot_mixins\\rules.jsonl ^
        --recording ..\\corpus\\pilot_mixins\\recording_rules.jsonl ^
        --out results\\pilot_mixins_checker.jsonl --summary results\\SUMMARY_mixins.md --by-field origin_mixin
    python run_checker.py --agreement-only                  # rebuild AGREEMENT_50.md from existing output
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from silencecheck import Analyzer, RecordingIndex, __version__  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, templated_labels  # noqa: E402
from silencecheck.api import M_ALIAS, classify_rule, manifestation  # noqa: E402,F401  (run_checker.manifestation)
from silencecheck.config import (DEFAULT_CONTRACT, DEFAULT_IDENTITY_LABELS,  # noqa: E402
                                 DEFAULT_INSTANCE_RELABELLED, DEFAULT_NONPINNING_LABELS)
from silencecheck.contract import CONTRACTS  # noqa: E402
from silencecheck.report import read_jsonl, write_agreement, write_summary  # noqa: E402

CORPUS = HERE.parent.parent / "corpus"


def parser_version():
    try:
        from importlib.metadata import version
        return version("promql-parser")
    except Exception:  # pragma: no cover
        return "unknown"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rules", default=str(CORPUS / "pilot" / "rules.jsonl"))
    ap.add_argument("--recording", default=str(CORPUS / "pilot" / "recording_rules.jsonl"))
    ap.add_argument("--out", default=str(HERE / "results" / "pilot_checker.jsonl"))
    ap.add_argument("--summary", default=str(HERE / "results" / "SUMMARY.md"))
    ap.add_argument("--title", default="pilot corpus (corpus/pilot)")
    ap.add_argument("--contract", default=DEFAULT_CONTRACT, choices=CONTRACTS,
                    help="identity contract when no explicit --identity-labels/--nonpinning-labels/"
                         "--instance-relabelled/--composite is given (v1.6 default: exp = contract (iii))")
    ap.add_argument("--identity-labels", default=None,
                    help="comma-separated entity identity labels (explicit configuration; overrides --contract)")
    ap.add_argument("--nonpinning-labels", default=None,
                    help="identity labels that do not pin a series to one target (C1b, D51)")
    ap.add_argument("--instance-relabelled", action="store_true", default=None,
                    help="`instance` is relabelled to a value shared by several jobs: it pins only with `job`")
    ap.add_argument("--composite", default=None,
                    help="composite identity keys, e.g. pod:namespace (pod pins only together with namespace)")
    ap.add_argument("--by-field", default=None, help="extra per-field level table (e.g. origin_mixin)")
    ap.add_argument("--note", default="", help="free text appended to the summary")
    ap.add_argument("--labels", default=str(CORPUS / "pilot" / "g2_early_labels.json"),
                    help="hand labels for the agreement report ('' to skip)")
    ap.add_argument("--judgements", default=str(HERE / "results" / "agreement_judgements.json"))
    ap.add_argument("--agreement", default=str(HERE / "results" / "AGREEMENT_50.md"))
    ap.add_argument("--agreement-only", action="store_true")
    ap.add_argument("--no-core", action="store_true",
                    help="analyse all of F (do not mark constructs outside F_core unsupported; D84)")
    args = ap.parse_args(argv)

    explicit = any(x is not None for x in (args.identity_labels, args.nonpinning_labels, args.instance_relabelled,
                                           args.composite))
    identity = tuple(x.strip() for x in (args.identity_labels or ",".join(DEFAULT_IDENTITY_LABELS)).split(",")
                     if x.strip())
    nonpin = tuple(x.strip() for x in (args.nonpinning_labels if args.nonpinning_labels is not None
                                       else ",".join(DEFAULT_NONPINNING_LABELS)).split(",") if x.strip())
    rel = bool(args.instance_relabelled) if args.instance_relabelled is not None else DEFAULT_INSTANCE_RELABELLED
    comp = {}
    for item in (args.composite or "").split(","):
        if ":" in item:
            k, v = item.split(":", 1)
            comp.setdefault(k.strip(), []).extend(x.strip() for x in v.split("+") if x.strip())
    if args.agreement_only:
        rows = read_jsonl(args.out)
    else:
        rules = read_jsonl(args.rules)
        recs = read_jsonl(args.recording) if args.recording and Path(args.recording).exists() else []
        index = RecordingIndex(recs)
        if args.no_core or explicit:
            an = Analyzer(identity, index, nonpinning=nonpin, instance_relabelled=rel,
                          fixes=ALL_FIXES if args.no_core else CHECKER_FIXES, composite=comp or None)
            rows = [an.analyze_rule(r) for r in rules]
            used = "custom" if explicit else "def"
        else:
            # v1.6: the API entry point resolves the identity contract per rule (contract (iii) by default)
            rows = [classify_rule(r, index, None, contract=args.contract) for r in rules]
            for row in rows:
                for k in ("manifestation", "manifestations", "warn_pairs", "checker_version"):
                    row.pop(k, None)
            used = args.contract
        for row, rule in zip(rows, rules):
            add_v2_fields(row, rule)
        if args.by_field:
            for row, rule in zip(rows, rules):
                row.setdefault(args.by_field, rule.get(args.by_field))
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        meta = {"title": args.title, "version": __version__, "parser_version": parser_version(),
                "rules": _rel(args.rules), "recording": _rel(args.recording), "n_recording": len(recs),
                "identity": identity if used in ("custom", "def") else [f"per rule (contract {used})"],
                "nonpinning": nonpin if used in ("custom", "def") else [], "instance_relabelled": rel,
                "contract": used, "note": args.note}
        write_summary(rows, args.summary, meta, by_field=args.by_field)
        if index.parse_errors:
            print(f"recording-rule parse errors: {len(index.parse_errors)}")
        lv = {}
        for r in rows:
            lv[r["level"]] = lv.get(r["level"], 0) + 1
        print(f"{len(rows)} rules -> {args.out}; levels: {lv}")

    if args.labels and Path(args.labels).exists():
        labels = json.load(open(args.labels, encoding="utf-8"))
        ids = {r["rule_id"] for r in rows}
        if any(lab["rule_id"] in ids for lab in labels):
            judg = {}
            if args.judgements and Path(args.judgements).exists():
                judg = json.load(open(args.judgements, encoding="utf-8"))
            agree, n, dis = write_agreement(rows, labels, judg, args.agreement)
            print(f"agreement with hand labels: {agree}/{n}; disagreements: "
                  + ", ".join(f"#{lab['n']} {lab['label']}->{r['level']}" for lab, r in dis))


def add_v2_fields(row, rule):
    """Formal model v2 accounting fields. Since v1.2 (D62) `level` already agrees with the T2 view: rules with
    a name-inferred recording rule or a data-templated label are `unsupported`."""
    row["manifestation"] = manifestation(row.get("l3_subtype"), row.get("classes"))
    row["name_inferred_recording"] = any(e.get("scope") in ("unresolved", "cycle") or e.get("n_used") == 0
                                         for e in row.get("recording_rules_expanded") or [])
    row["value_templated_labels"] = templated_labels(rule.get("labels"))


def _rel(p):
    try:
        return str(Path(p).resolve().relative_to(HERE.parent.parent)).replace("\\", "/")
    except ValueError:
        return str(p)


if __name__ == "__main__":
    main()
