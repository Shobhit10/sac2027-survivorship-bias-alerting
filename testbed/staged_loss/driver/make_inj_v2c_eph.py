"""Derive driver/inj_v2c_eph.sh from driver/inj_v2c.sh (AMENDMENTS A4): the same ops, commands, tokens, transactional
rollback, watchdogs and read-back, but executed INSIDE the target pod's own injector ephemeral container `paper-inj`
(netshoot, NET_ADMIN + NET_RAW, shares only the pod netns). Mechanical substitutions only (asserted counts):
  1. header comment (delivery path)
  2. sandbox lookup (crictl / nsenter) -> hostname == pod check; X="" (commands act on the pod netns directly)
  3. watchdogs: `chroot /host nsenter --net=/proc/$SPID/ns/net -- ` removed; netns check reads /proc/self/ns/net
Usage: python make_inj_v2c_eph.py  (writes inj_v2c_eph.sh next to it and prints a unified diff summary)."""
import difflib
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
src = (HERE / "inj_v2c.sh").read_text(encoding="utf-8")
out = src


def sub(old, new, count):
    global out
    n = out.count(old)
    assert n == count, (old[:60], n, count)
    out = out.replace(old, new)


sub("""# Delivered over stdin to an EXISTING per-node debug pod (netshoot, hostPID, host root at /host):
#   kubectl exec -i -n default <dbg> -- sh -s -- <op> <pod> [args...] < inj.sh
# It never writes to the host filesystem: tokens and failure markers live in the debug container's own /tmp.
# Host binaries (crictl, tc, iptables, nsenter) are used through `chroot /host`, as in tools/lib/fault_lib.sh.""",
    """# A4 variant (make_inj_v2c_eph.py): delivered over stdin to the target pod's OWN injector ephemeral container
# `paper-inj` (netshoot, NET_ADMIN + NET_RAW only, shares only the pod network namespace; not privileged):
#   kubectl exec -i -n <ns> <pod> -c paper-inj -- sh -s -- <op> <pod> [args...] < inj_v2c_eph.sh
# No host access, no crictl/nsenter: tc/iptables act on the pod netns directly. Tokens, watchdogs and failure markers
# live in the injector container's own /tmp and process table. Everything else is inj_v2c.sh unchanged.""", 1)

old_sandbox = re.search(r'SID=\$\(chroot /host crictl pods.*?echo "SANDBOX pod=\$POD sid=.*?\n', out, flags=re.S).group(0)
sub(old_sandbox, """[ "$(hostname)" = "$POD" ] || { echo "ERR_POD_MISMATCH hostname=$(hostname) pod=$POD"; exit 2; }
SPID=self
NSI=$(readlink /proc/self/ns/net)
X=""
echo "SANDBOX pod=$POD mode=ephemeral netns=$NSI"
""", 1)
sub("chroot /host nsenter --net=/proc/$SPID/ns/net -- ", "", 4)
sub('readlink /proc/$SPID/ns/net 2>/dev/null', 'readlink /proc/self/ns/net 2>/dev/null', 2)
code_lines = [ln for ln in out.splitlines() if not ln.lstrip().startswith("#")]
assert not any(w in ln for ln in code_lines for w in ("chroot", "nsenter", "crictl")), "host access left"
assert out.count("NSN=sock-shop") == 1
(HERE / "inj_v2c_eph.sh").write_text(out, encoding="utf-8", newline="\n")
d = list(difflib.unified_diff(src.splitlines(), out.splitlines(), "inj_v2c.sh", "inj_v2c_eph.sh", lineterm="", n=0))
print("\n".join(d))
print(f"# {sum(1 for x in d if x.startswith('-') and not x.startswith('---'))} lines removed, "
      f"{sum(1 for x in d if x.startswith('+') and not x.startswith('+++'))} added")
