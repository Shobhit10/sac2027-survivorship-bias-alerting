#!/bin/sh
# Injection helper, v2c-live variant of the RQ4 inj.sh v1.1 (make_inj_v2c.py): optional source match in ipt_on.
# Delivered over stdin to an EXISTING per-node debug pod (netshoot, hostPID, host root at /host):
#   kubectl exec -i -n default <dbg> -- sh -s -- <op> <pod> [args...] < inj.sh
# It never writes to the host filesystem: tokens and failure markers live in the debug container's own /tmp.
# Host binaries (crictl, tc, iptables, nsenter) are used through `chroot /host`, as in tools/lib/fault_lib.sh.
#
# ops:
#   state     <pod>                              read-only: sandbox, qdisc, filter count, INPUT rules, tokens, watchdogs
#   netem_on  <pod> <nonce> <dur_s> <delay_ms>   prio root + netem on band 3; ports 15020/15021/15090 bypass
#   netem_off <pod>                              remove root qdisc (if not default); verified; then token + watchdog
#   ipt_on    <pod> <port> <nonce> <dur_s> [src] insert one INPUT rule for tcp/<port> on eth0 (from src only, if
#                                                given), tagged paperS-<nonce>
#   ipt_off   <pod> <port>                       remove every paperS rule for <port>; verified; then token + watchdog
#   reap      <pod>                              only if the netns is clean: stop watchdogs, remove tokens and markers
#
# v1.1 safety (review item B5; see INJ_V11_NOTES.md):
# - Every *_on op is TRANSACTIONAL. After its first change an EXIT trap rolls everything back unless the op reaches
#   the ARMED state (all parts installed, token written, watchdog verified running, in-script read-back OK).
# - *_on refuses to start if leftovers of the same kind already exist (fail closed, nothing is touched).
# - The self-limiting watchdog retries removal (5 attempts, back-off) and removes its token only after a clean
#   read-back. If removal keeps failing it keeps the token and writes /tmp/paperS_FAIL_<kind>_<pod>, which makes the
#   driver's strict clean check fail.
# - *_off is idempotent and verified. If removal fails, the token and watchdog are kept as the backstop.
set -u
OP=$1; POD=$2; shift 2
NSN=sock-shop
SID=$(chroot /host crictl pods --namespace "$NSN" --name "^${POD}\$" --state Ready -q 2>/dev/null | sed '/^$/d')
CNT=$(printf '%s\n' "$SID" | sed '/^$/d' | grep -c . )
if [ "$CNT" != "1" ]; then echo "ERR_SANDBOX_COUNT=$CNT pod=$POD"; exit 2; fi
SPID=$(chroot /host crictl inspectp --output go-template --template '{{.info.pid}}' "$SID" 2>/dev/null | tr -d '\r')
case "$SPID" in ''|*[!0-9]*) echo "ERR_SPID=$SPID"; exit 2 ;; esac
[ "$SPID" -le 1 ] && { echo "ERR_SPID=$SPID"; exit 2; }
NSI=$(readlink /proc/"$SPID"/ns/net)
X="chroot /host nsenter --net=/proc/$SPID/ns/net --"
echo "SANDBOX pod=$POD sid=$(echo "$SID" | cut -c1-13) spid=$SPID netns=$NSI"

readback() {
  echo "RB_QDISC: $($X tc qdisc show dev eth0 | tr '\n' ';')"
  echo "RB_FILTERS: $($X tc filter show dev eth0 2>/dev/null | grep -c 'flowid 1:1')"
  echo "RB_IPT: $($X iptables -S INPUT 2>/dev/null | grep -v '^#' | tr '\n' ';')"
  echo "RB_TOKENS: $(ls /tmp 2>/dev/null | grep "paperS_.*_${POD}" | tr '\n' ' ')"
  echo "RB_SLEEPERS: $(ps -eo args 2>/dev/null | grep "^sh -c " | grep "paperS-sleeper-.*-${POD}" | sed "s/.*paperS-sleeper-/paperS-sleeper-/" | tr '\n' ' ')"
  echo "RB_FAILMARKS: $(ls /tmp 2>/dev/null | grep "^paperS_FAIL_.*_${POD}\$" | tr '\n' ' ')"
}

# --- state predicates (all read-only)
netem_present() { $X tc qdisc show dev eth0 2>/dev/null | grep -q -E 'netem|prio'; }
nfilt() { $X tc filter show dev eth0 2>/dev/null | grep -c 'flowid 1:1'; }
rule_present() { $X iptables -S INPUT 2>/dev/null | grep -q -e "--comment paperS-$1"; }        # by nonce
port_rules() { $X iptables -S INPUT 2>/dev/null | grep -e "--dport $1 " | grep 'paperS-'; }   # any paperS rule

# --- watchdogs: `sh -c <script> paperS-sleeper-<kind>-<pod> <nonce>`; matched on the full name, never on our own argv
wd_pids() {  # $1 = kind (netem | ipt<port> | any), $2 = nonce (optional)
  if [ "$1" = any ]; then n="paperS-sleeper-"; else n="paperS-sleeper-$1-$POD"; fi
  ps -eo pid,args 2>/dev/null | awk -v n="$n" -v pod="-$POD" -v c="${2:-}" '
    $2 == "sh" && $3 == "-c" && index($0, n) {
      if (n == "paperS-sleeper-" && index($0, pod) == 0) next
      if (c != "" && index($0, " " c) == 0) next
      print $1 }'
}
wd_kill() { for p in $(wd_pids "$@"); do kill "$p" 2>/dev/null; done; }
wd_wait() {  # wait up to 5 s for the watchdog to be visible under its name and nonce
  i=0; while [ $i -lt 5 ]; do [ -n "$(wd_pids "$1" "$2")" ] && return 0; sleep 1; i=$((i+1)); done; return 1
}

NETEM_WD='sleep "$DUR"
T=/tmp/paperS_netem_$POD
[ "$(cat "$T" 2>/dev/null)" = "$NONCE" ] || exit 0
if [ "$(readlink /proc/$SPID/ns/net 2>/dev/null)" != "$NSI" ]; then echo "$NONCE netns-changed" > /tmp/paperS_FAIL_netem_$POD; exit 1; fi
i=0
while [ $i -lt 5 ]; do
  chroot /host nsenter --net=/proc/$SPID/ns/net -- tc qdisc del dev eth0 root >/dev/null 2>&1
  if ! chroot /host nsenter --net=/proc/$SPID/ns/net -- tc qdisc show dev eth0 2>/dev/null | grep -q -E "netem|prio"; then rm -f "$T"; exit 0; fi
  i=$((i+1)); sleep $((i*BK))
done
echo "$NONCE removal-failed" > /tmp/paperS_FAIL_netem_$POD
exit 1'

IPT_WD='sleep "$DUR"
T=/tmp/paperS_ipt${PORT}_$POD
[ "$(cat "$T" 2>/dev/null)" = "$NONCE" ] || exit 0
if [ "$(readlink /proc/$SPID/ns/net 2>/dev/null)" != "$NSI" ]; then echo "$NONCE netns-changed" > /tmp/paperS_FAIL_ipt${PORT}_$POD; exit 1; fi
i=0
while [ $i -lt 5 ]; do
  chroot /host nsenter --net=/proc/$SPID/ns/net -- iptables -D INPUT $SRCOPT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP >/dev/null 2>&1
  if ! chroot /host nsenter --net=/proc/$SPID/ns/net -- iptables -S INPUT 2>/dev/null | grep -q -e "--comment paperS-$NONCE"; then rm -f "$T"; exit 0; fi
  i=$((i+1)); sleep $((i*BK))
done
echo "$NONCE removal-failed" > /tmp/paperS_FAIL_ipt${PORT}_$POD
exit 1'

# --- transaction: ARMED=0 between the first change and the armed state; the EXIT trap rolls back in that window
ARMED=1
WDPID=""
SRCOPT=""
wd_stop() {  # rollback only: stop a just-started watchdog by PID, then by name (it may not have exec'd yet)
  [ -n "$WDPID" ] && kill "$WDPID" 2>/dev/null
  wd_kill "$@"; sleep 1; wd_kill "$@"
}
rollback() {
  case "$OP" in
    netem_on)
      rm -f "/tmp/paperS_netem_${POD}"; wd_stop netem "$NONCE"
      j=0; while netem_present && [ $j -lt 3 ]; do $X tc qdisc del dev eth0 root >/dev/null 2>&1; j=$((j+1)); done ;;
    ipt_on)
      rm -f "/tmp/paperS_ipt${PORT}_${POD}"; wd_stop "ipt$PORT" "$NONCE"
      j=0; while rule_present "$NONCE" && [ $j -lt 3 ]; do
        $X iptables -D INPUT $SRCOPT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP >/dev/null 2>&1; j=$((j+1))
      done ;;
  esac
}
on_exit() {
  rc=$?
  trap - EXIT
  if [ "$ARMED" = 0 ]; then
    echo "ERR_ROLLBACK op=$OP pod=$POD rc=$rc"
    rollback
    readback
    case "$OP" in
      netem_on) netem_present && echo "ERR_ROLLBACK_RESIDUE netem" ;;
      ipt_on)   rule_present "$NONCE" && echo "ERR_ROLLBACK_RESIDUE ipt$PORT" ;;
    esac
    [ "$rc" -eq 0 ] && rc=3
  fi
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 130' INT TERM HUP

BK=${PAPERS_BACKOFF:-2}

case "$OP" in
  state)
    readback ;;
  netem_on)
    NONCE=$1; DUR=$2; DMS=$3
    if netem_present; then echo "ERR_PREEXISTING_QDISC"; readback; exit 3; fi
    ARMED=0
    $X tc qdisc replace dev eth0 root handle 1: prio bands 3 priomap 2 2 2 2 2 2 2 2 2 2 2 2 2 2 2 2 || { echo ERR_TC_ROOT; exit 3; }
    $X tc qdisc replace dev eth0 parent 1:3 handle 30: netem delay "${DMS}ms" || { echo ERR_TC_NETEM; exit 3; }
    for port in 15020 15021 15090; do
      $X tc filter add dev eth0 protocol ip parent 1: prio 1 u32 match ip protocol 6 0xff match ip sport $port 0xffff flowid 1:1 || { echo ERR_TC_FILTER; exit 3; }
    done
    echo "$NONCE" > "/tmp/paperS_netem_${POD}" || { echo ERR_TOKEN; exit 3; }
    POD="$POD" NONCE="$NONCE" SPID="$SPID" NSI="$NSI" DUR="$DUR" BK="$BK" setsid sh -c "$NETEM_WD" "paperS-sleeper-netem-$POD" "$NONCE" </dev/null >/dev/null 2>&1 &
    WDPID=$!
    wd_wait netem "$NONCE" || { echo ERR_WATCHDOG; exit 3; }
    { netem_present && [ "$(nfilt)" = 3 ] && [ "$(cat "/tmp/paperS_netem_${POD}" 2>/dev/null)" = "$NONCE" ]; } || { echo ERR_VERIFY; exit 3; }
    ARMED=1
    readback ;;
  netem_off)
    j=0; while netem_present && [ $j -lt 3 ]; do $X tc qdisc del dev eth0 root >/dev/null 2>&1; j=$((j+1)); done
    if netem_present; then echo "ERR_TC_DEL"; readback; exit 3; fi
    rm -f "/tmp/paperS_netem_${POD}"; wd_kill netem
    readback ;;
  ipt_on)
    PORT=$1; NONCE=$2; DUR=$3; SRC=${4:-}; SRCOPT=""
    if [ -n "$SRC" ]; then
      case "$SRC" in *[!0-9./]*) echo "ERR_SRC $SRC"; exit 4 ;; esac
      SRCOPT="-s $SRC"
    fi
    if [ -n "$(port_rules "$PORT")" ]; then echo "ERR_PREEXISTING_RULE port=$PORT"; readback; exit 3; fi
    ARMED=0
    $X iptables -I INPUT 1 $SRCOPT -i eth0 -p tcp --dport "$PORT" -m comment --comment "paperS-$NONCE" -j DROP || { echo ERR_IPT_ADD; exit 3; }
    echo "$NONCE" > "/tmp/paperS_ipt${PORT}_${POD}" || { echo ERR_TOKEN; exit 3; }
    POD="$POD" NONCE="$NONCE" SPID="$SPID" NSI="$NSI" DUR="$DUR" PORT="$PORT" BK="$BK" SRCOPT="$SRCOPT" setsid sh -c "$IPT_WD" "paperS-sleeper-ipt$PORT-$POD" "$NONCE" </dev/null >/dev/null 2>&1 &
    WDPID=$!
    wd_wait "ipt$PORT" "$NONCE" || { echo ERR_WATCHDOG; exit 3; }
    { rule_present "$NONCE" && [ "$(cat "/tmp/paperS_ipt${PORT}_${POD}" 2>/dev/null)" = "$NONCE" ]; } || { echo ERR_VERIFY; exit 3; }
    ARMED=1
    readback ;;
  ipt_off)
    PORT=$1
    j=0
    while [ -n "$(port_rules "$PORT")" ] && [ $j -lt 3 ]; do
      port_rules "$PORT" | sed 's/^-A /-D /' | while read -r spec; do eval "$X iptables $spec" >/dev/null 2>&1; done
      j=$((j+1))
    done
    if [ -n "$(port_rules "$PORT")" ]; then echo "ERR_IPT_DEL port=$PORT"; readback; exit 3; fi
    rm -f "/tmp/paperS_ipt${PORT}_${POD}"; wd_kill "ipt$PORT"
    readback ;;
  reap)
    if netem_present || $X iptables -S INPUT 2>/dev/null | grep -q 'paperS-'; then echo "ERR_REAP_RESIDUE"; readback; exit 3; fi
    wd_kill any
    for f in $(ls /tmp 2>/dev/null | grep "^paperS_FAIL_.*_${POD}\$"); do echo "ERR_FAILMARK_CLEARED $f: $(cat "/tmp/$f" 2>/dev/null)"; done
    for f in $(ls /tmp 2>/dev/null | grep "^paperS_.*_${POD}\$"); do rm -f "/tmp/$f"; done
    readback ;;
  *)
    echo "ERR_OP $OP"; exit 4 ;;
esac
exit 0