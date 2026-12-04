"""Stage 4: coverage + heuristic screens for the GitHub corpus using the pilot analyser (imported, unchanged
helpers: ast_features, token_features, derive, Resolver, Screen, write_coverage, write_structure).

Only difference to the pilot's main loop: recording-rule expansion is resolved **per repository** (a
recording-rule name is only substituted with recording rules from the same repo), because unrelated repos
reuse recording-rule names. Rules whose screen raises an exception are recorded as unscreened.

Usage: python -B scripts/analyze_github.py
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import collections  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import GH_DIR, analyze_corpus as A, common  # noqa: E402

sys.setrecursionlimit(20000)


def main():
    out = GH_DIR
    rules = common.read_jsonl(out / "rules.jsonl")
    records = common.read_jsonl(out / "recording_rules.jsonl")
    rec_by_repo = collections.defaultdict(list)
    for r in records:
        rec_by_repo[r["repo"]].append(r)
    rec_parse_fail = []
    for r in records:
        try:
            A.pp.parse(r["expr"])
        except Exception as exc:
            rec_parse_fail.append({"rule_id": r["rule_id"], "record": r["record"], "error": str(exc)[:300]})
    resolvers = {}
    per_rule, failures, screen_errors = [], [], []
    xcheck = collections.Counter()
    xcheck_examples = collections.defaultdict(list)
    screen_raw = A.Screen(None)
    current_repo = None
    for i, r in enumerate(rules):
        repo = r["repo"]
        if repo != current_repo:
            current_repo = repo
            A.REC_NAMES.clear()
            A.REC_NAMES.update(x["record"] for x in rec_by_repo.get(repo, []))
            if repo not in resolvers:
                resolvers[repo] = A.Resolver(rec_by_repo.get(repo, []))
            resolver = resolvers[repo]
            screen_exp = A.Screen(resolver)
        expr = r["expr"]
        row = {"rule_id": r["rule_id"], "source_key": r["source_key"], "alert_name": r["alert_name"], "repo": repo}
        try:
            ast = A.pp.parse(expr)
            row["parser"] = "promql-parser"
        except Exception as exc:
            ast = None
            row["parser"] = "tokenizer-fallback"
            failures.append({"rule_id": r["rule_id"], "source_key": r["source_key"], "alert_name": r["alert_name"],
                             "expr": expr[:2000], "error": str(exc).splitlines()[0][:300] if str(exc) else repr(exc)})
        try:
            tf, tfn, trefs = A.token_features(expr, frozenset(A.REC_NAMES))
            tok_ok = True
        except Exception as exc:
            tf, tfn, trefs, tok_ok = set(), set(), set(), False
            row["tokenizer_error"] = str(exc)[:200]
        tok_feats = A.derive(tf, tfn, trefs)
        if ast is not None:
            f, fn_names, refs = A.ast_features(ast)
            feats = A.derive(f, fn_names, refs)
            fe, fn_e, _ = A.ast_features(ast, resolver)
            feats_exp = A.derive(fe, fn_e, refs)
            try:
                row["screen"] = screen_raw.screen(ast)
                row["screen_expanded"] = screen_exp.screen(ast) if refs else row["screen"]
            except Exception as exc:
                row["screen"] = row["screen_expanded"] = None
                row["screen_error"] = f"{type(exc).__name__}: {str(exc)[:150]}"
                screen_errors.append({"rule_id": r["rule_id"], "error": row["screen_error"]})
            row["ast_canonical_key"] = A.sha1_hex(str(ast))
            if tok_ok:
                for feat in set(A.FEATURE_ORDER) | feats | tok_feats:
                    a, b = feat in feats, feat in tok_feats
                    xcheck[(feat, a, b)] += 1
                    if a != b and len(xcheck_examples[feat]) < 3:
                        xcheck_examples[feat].append({"rule_id": r["rule_id"], "ast": a, "tokenizer": b})
        else:
            fn_names, refs = tfn, trefs
            feats = tok_feats
            fe, fn_e = set(tf), set(tfn)
            for name in trefs:
                if name in resolver.asts:
                    sub, sub_fn, _ = A.ast_features(resolver.asts[name], resolver)
                    fe |= sub
                    fn_e |= sub_fn
            feats_exp = A.derive(fe, fn_e, trefs)
            row["screen"] = None
            row["screen_expanded"] = None
        row["features"] = sorted(feats)
        row["features_expanded"] = sorted(feats_exp)
        row["functions"] = sorted(fn_names)
        row["recording_rule_refs"] = sorted(refs)
        per_rule.append(row)
        if (i + 1) % 5000 == 0:
            print(f"{i + 1}/{len(rules)}", flush=True)

    texts = collections.defaultdict(list)
    for r in records:
        texts[r["record"]].append(r["expr"])
    pseudo = SimpleNamespace(texts=dict(texts), asts={})
    common.write_jsonl(out / "rule_screen.jsonl", per_rule)
    A.write_coverage(out, rules, per_rule, failures, rec_parse_fail, xcheck, xcheck_examples, pseudo)
    A.write_structure(out, rules, per_rule)
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    cov["notes"].append("GitHub corpus: recording-rule expansion resolves names only against recording rules from the same repository.")
    cov["screen_errors"] = screen_errors
    (out / "coverage.json").write_text(json.dumps(cov, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"rules={len(rules)} parse_failures={len(failures)} screen_errors={len(screen_errors)}")


if __name__ == "__main__":
    main()
