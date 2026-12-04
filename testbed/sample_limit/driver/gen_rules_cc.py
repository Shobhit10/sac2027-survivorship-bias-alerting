"""Rules for the C5 common-cause study (ps-cc), derived MECHANICALLY from locked/read-only sources:

  * v1.1 (the 3 public-shape rules R-H3q-dest, R-H2, R-kff; the source-reported control R-H3q-src; the locked latch
    R-latch, R-hold and the info rules R-unk, R-insuff): testbed\\main\\locked\\paper-s-rq4.rules.yml with every
    "sock-shop" replaced by "ps-cc" (namespace selectors and the label app); nothing else changes.
  * v2c (current guard): rq5_remedies\\guard_contract\\v2c\\rules\\v2c_paper-s-rq4.rules.yml (READ-ONLY, copied) with
    "sock-shop" -> "ps-cc", the alert/record prefix paperS -> paperSv2c and the group paper-s-rq4 -> paper-s-rq4-v2c, so
    both rule sets run side by side in one Prometheus without sharing ALERTS series.
The source SHA-256 values are asserted, so a changed source cannot be used silently.

  python gen_rules_cc.py   -> rules\\cc-v11.rules.yml, rules\\cc-v2c.rules.yml, rules\\RULES_PROVENANCE.json
"""
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SRC_V11 = os.path.join(ROOT, "testbed", "main", "locked", "paper-s-rq4.rules.yml")
SRC_V2C = os.path.join(ROOT, "rq5_remedies", "guard_contract", "v2c", "rules", "v2c_paper-s-rq4.rules.yml")
OUT = os.path.join(HERE, "rules")
V11_SHA = "DBE9540B01D889FBC67D53F1BECDCD0E0F395D74DE28023BA3C7C8FFEC856262"   # main\LOCK_MANIFEST.txt
V2C_SHA = "A045E80CA9E5741AB3195032CEA3A65423F9258A321172F99ED254F11E160786"   # v2c\PREREG_V2C.sha256


def sha(b):
    return hashlib.sha256(b).hexdigest().upper()


def main():
    os.makedirs(OUT, exist_ok=True)
    v11 = open(SRC_V11, "rb").read()
    v2c = open(SRC_V2C, "rb").read()
    assert sha(v11) == V11_SHA and sha(v2c) == V2C_SHA, "locked source rules changed"
    t11 = v11.decode("utf-8")
    n11 = t11.count("sock-shop")
    o11 = t11.replace("sock-shop", "ps-cc")
    t2 = v2c.decode("utf-8")
    n2 = t2.count("sock-shop")
    o2 = t2.replace("sock-shop", "ps-cc")
    n_alert = len(re.findall(r"paperS_", o2))
    n_rec = len(re.findall(r"paperS:", o2))
    o2 = o2.replace("paperS_", "paperSv2c_").replace("paperS:", "paperSv2c:")
    assert o2.count("- name: paper-s-rq4\n") == 1
    o2 = o2.replace("- name: paper-s-rq4\n", "- name: paper-s-rq4-v2c\n", 1)
    # residual checks: no sock-shop anywhere, no un-prefixed paperS identifiers left in v2c
    assert "sock-shop" not in o11 and "sock-shop" not in o2
    assert not re.search(r"paperS[_:]", o2.replace("paperSv2c_", "").replace("paperSv2c:", ""))
    f11, f2 = os.path.join(OUT, "cc-v11.rules.yml"), os.path.join(OUT, "cc-v2c.rules.yml")
    open(f11, "w", encoding="utf-8", newline="\n").write(o11)
    open(f2, "w", encoding="utf-8", newline="\n").write(o2)
    prov = {"v11": {"source": os.path.relpath(SRC_V11, ROOT), "source_sha256": sha(v11), "replacements_sock-shop": n11,
                    "output": "rules/cc-v11.rules.yml", "output_sha256": sha(o11.encode())},
            "v2c": {"source": os.path.relpath(SRC_V2C, ROOT), "source_sha256": sha(v2c), "replacements_sock-shop": n2,
                    "renamed_alert_tokens": n_alert, "renamed_record_tokens": n_rec,
                    "output": "rules/cc-v2c.rules.yml", "output_sha256": sha(o2.encode())}}
    json.dump(prov, open(os.path.join(OUT, "RULES_PROVENANCE.json"), "w"), indent=1)
    print(json.dumps(prov, indent=1))


if __name__ == "__main__":
    main()
