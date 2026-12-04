"""Generate rules/v2c.sock-shop.rules.yml from the v2b rules (asserting their SHA-256).

v2c = v2b AND obligation X (offset-invariance of every rate input, GUARD_V2C.md Lemma 1'):
for every bucket series sigma read by the condition's selector at t,
    Delta(sigma) == 0   or   min_over_time(sigma[2m]) * (count_over_time(sigma[2m]) - 1) >= 1.1000001 * Delta(sigma),
    Delta(sigma) = max_over_time(sigma[2m]) - min_over_time(sigma[2m]).
Under T4 (no reset in the window) min/max are the first/last in-window samples; the clause then implies that the
counter zero-point clamp of extrapolatedRate cannot bind for the observed values plus ANY constant c >= 0, so the
condition's rates are the same in every world that differs from the observed one by lost pre-window counts.
Nothing else changes: the latch, hold, Unknown and every other v2b obligation are byte-identical.
To check: python -B make_v2c_rules.py --check (compares with the shipped file instead of writing it)
python -B make_v2c_rules.py
"""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
V2B = HERE / "rules" / "v2b.sock-shop.rules.yml"
V2C = HERE / "rules" / "v2c.sock-shop.rules.yml"
V2B_SHA = "335781B77B22D55B0BA7320C00FA5A9867FA63820EC062DF44C5BF45453B1F87"
SEL = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
       'destination_workload_namespace="sock-shop",reporter="destination"}')
X = ("        and on() absent((min_over_time({s}[2m]) * (count_over_time({s}[2m]) - 1))"
     " < (1.1000001 * (max_over_time({s}[2m]) - min_over_time({s}[2m]))))").format(s=SEL)
ANCHOR = "      )\n      or on() vector(0)\n  - record: paperS:catalogue_ok_suff"


def main():
    src = V2B.read_bytes()
    assert hashlib.sha256(src).hexdigest().upper() == V2B_SHA, "v2b rules changed"
    text = src.decode("utf-8")
    assert text.count(ANCHOR) == 1
    out = text.replace(ANCHOR, X + "\n" + ANCHOR, 1)
    out = out.replace("# G-guard v2b (v2 + departed-object window obligation; make_v2_rules.py)",
                      "# G-guard v2c (v2b + offset-invariance obligation X; v2c\\make_v2c_rules.py)", 1)
    if "--check" in __import__("sys").argv:
        same = V2C.read_bytes() == out.encode("utf-8")
        print("v2c rules identical to", V2C.name, ":", same)
        raise SystemExit(0 if same else 1)
    V2C.parent.mkdir(exist_ok=True)
    V2C.write_text(out, encoding="utf-8", newline="\n")
    print("wrote", V2C, hashlib.sha256(V2C.read_bytes()).hexdigest().upper())


if __name__ == "__main__":
    main()
