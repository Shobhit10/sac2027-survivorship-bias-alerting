"""Derive inj_v2c.sh from the locked RQ4 inj.sh v1.1 (SHA-256 asserted) by exact, listed substitutions.

The ONLY functional change: `ipt_on <pod> <port> <nonce> <dur> [<src>]` accepts an optional source address/CIDR. With
<src> the DROP rule matches only that source (`-s <src>`), both when it is inserted and when the self-limiting
watchdog deletes it. Without <src> the behaviour is byte-for-byte the v1.1 behaviour. `ipt_off` already deletes every
paperS rule of the port from `iptables -S` output (which includes `-s`), and every other op is unchanged: the
transactional on-ops, rollback, refusal on leftovers, verified watchdogs, tokens, failure markers and `reap`.
Why: the dedicated Prometheus of this study is the only scraper whose scrapes must fail; blocking only its pod IP
leaves the shared monitoring stack untouched and keeps kubelet probes (node IP) working, which makes condition A
feasible on Online Boutique, whose Istio-rewritten app probes share tcp/15020 with the scrape.
python -B make_inj_v2c.py
"""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "inj_v11_source.sh"
DST = HERE / "inj_v2c.sh"
SRC_SHA = "a49210d81131bba9dc34ba61e0ae21c02c7e1518b19d9fd27dc2b0a765456b86"

SUBS = [
    ("# Injection helper for the RQ4 main runs (v1.1; v1.0 kept as inj_v1.0.sh, pilot copy in ../pilot/scripts/).",
     "# Injection helper, v2c-live variant of the RQ4 inj.sh v1.1 (make_inj_v2c.py): optional source match in ipt_on."),
    ("#   ipt_on    <pod> <port> <nonce> <dur_s>       insert one INPUT rule for tcp/<port> on eth0, tagged paperS-<nonce>",
     "#   ipt_on    <pod> <port> <nonce> <dur_s> [src] insert one INPUT rule for tcp/<port> on eth0 (from src only, if\n"
     "#                                                given), tagged paperS-<nonce>"),
    ('  chroot /host nsenter --net=/proc/$SPID/ns/net -- iptables -D INPUT -i eth0 -p tcp --dport "$PORT" -m comment '
     '--comment "paperS-$NONCE" -j DROP >/dev/null 2>&1',
     '  chroot /host nsenter --net=/proc/$SPID/ns/net -- iptables -D INPUT $SRCOPT -i eth0 -p tcp --dport "$PORT" -m '
     'comment --comment "paperS-$NONCE" -j DROP >/dev/null 2>&1'),
    ('        $X iptables -D INPUT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP '
     '>/dev/null 2>&1; j=$((j+1))',
     '        $X iptables -D INPUT $SRCOPT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP '
     '>/dev/null 2>&1; j=$((j+1))'),
    ("    PORT=$1; NONCE=$2; DUR=$3\n",
     "    PORT=$1; NONCE=$2; DUR=$3; SRC=${4:-}; SRCOPT=\"\"\n"
     "    if [ -n \"$SRC\" ]; then\n"
     "      case \"$SRC\" in *[!0-9./]*) echo \"ERR_SRC $SRC\"; exit 4 ;; esac\n"
     "      SRCOPT=\"-s $SRC\"\n"
     "    fi\n"),
    ('    $X iptables -I INPUT 1 -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP || '
     '{ echo ERR_IPT_ADD; exit 3; }',
     '    $X iptables -I INPUT 1 $SRCOPT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP || '
     '{ echo ERR_IPT_ADD; exit 3; }'),
    ('    POD="$POD" NONCE="$NONCE" SPID="$SPID" NSI="$NSI" DUR="$DUR" PORT="$PORT" BK="$BK" setsid sh -c "$IPT_WD"',
     '    POD="$POD" NONCE="$NONCE" SPID="$SPID" NSI="$NSI" DUR="$DUR" PORT="$PORT" BK="$BK" SRCOPT="$SRCOPT" '
     'setsid sh -c "$IPT_WD"'),
]


def main():
    raw = SRC.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SRC_SHA, "inj.sh v1.1 source changed"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    for a, b in SUBS:
        n = text.count(a)
        assert n == 1, f"substitution anchor found {n} times: {a[:70]!r}"
        text = text.replace(a, b, 1)
    # the rollback path must know SRCOPT even when ipt_on fails before its assignment (set -u)
    text = text.replace("ARMED=1\nWDPID=\"\"\n", "ARMED=1\nWDPID=\"\"\nSRCOPT=\"\"\n", 1)
    assert "SRCOPT=\"\"\n" in text
    DST.write_text(text, encoding="utf-8", newline="\n")
    print("wrote", DST, hashlib.sha256(DST.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
