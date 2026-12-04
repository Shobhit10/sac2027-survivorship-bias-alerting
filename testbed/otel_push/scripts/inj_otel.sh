#!/bin/sh
# C6 otel-stack injection helper. Adapted from testbed/main/inj.sh v1.1 (same safety design), but it runs INSIDE the
# target pod's own injector ephemeral container `paper-inj` (netshoot, NET_ADMIN+NET_RAW, shares only the pod netns):
#   kubectl exec -i -n ps-otel <pod> -c paper-inj -- sh -s -- <op> <pod> [args...] < inj_otel.sh
# No host access, no nsenter: `tc`/`iptables` act on the pod netns directly. Tokens, watchdogs and failure markers
# live in the injector container's own /tmp and process table.
#
# ops:
#   state     <pod>                              read-only: qdisc, bypass filters, paperS iptables rules, tokens, watchdogs
#   netem_on  <pod> <nonce> <dur_s> <delay_ms>   prio root + netem on band 3; OTLP export (dport 4318/4317) bypasses
#   netem_off <pod>                              remove root qdisc; verified; then token + watchdog
#   ipt_on    <pod> <kind> <nonce> <dur_s>       kind otlp : OUTPUT -o eth0 tcp dport 4318 DROP (push to collector lost)
#                                                kind ready: INPUT -i lo tcp dport 8080 REJECT tcp-reset (exec readiness
#                                                            probe /app/healthcheck fails; service traffic on eth0 unaffected)
#   ipt_off   <pod> <kind>                       remove every paperS rule of that kind; verified; then token + watchdog
#   reap      <pod>                              only if the netns is clean: stop watchdogs, remove tokens and markers
#
# Safety (as inj.sh v1.1): *_on is transactional (EXIT trap rolls back unless ARMED), refuses on leftovers of the same
# kind, arms a self-limiting watchdog (5 attempts, back-off; on failure keeps the token and writes
# /tmp/paperS_FAIL_<kind>_<pod>); *_off is idempotent and verified.
set -u
OP=$1; POD=$2; shift 2
[ "$(hostname)" = "$POD" ] || { echo "ERR_POD_MISMATCH hostname=$(hostname) pod=$POD"; exit 2; }
NSI=$(readlink /proc/self/ns/net)
echo "INJ pod=$POD netns=$NSI"

ipt_chain() { case "$1" in otlp) echo OUTPUT ;; ready) echo INPUT ;; *) echo BAD ;; esac; }
ipt_spec() {  # $1 kind, $2 nonce
  case "$1" in
    otlp)  echo "OUTPUT -o eth0 -p tcp --dport 4318 -m comment --comment paperS-$2 -j DROP" ;;
    ready) echo "INPUT -i lo -p tcp --dport 8080 -m comment --comment paperS-$2 -j REJECT --reject-with tcp-reset" ;;
  esac
}
ipt_match() { case "$1" in otlp) echo "--dport 4318 " ;; ready) echo "--dport 8080 " ;; esac; }

readback() {
  echo "RB_QDISC: $(tc qdisc show dev eth0 | tr '\n' ';')"
  echo "RB_FILTERS: $(tc filter show dev eth0 2>/dev/null | grep -c 'flowid 1:1')"
  echo "RB_IPT: $( (iptables -S INPUT; iptables -S OUTPUT) 2>/dev/null | grep 'paperS-' | tr '\n' ';')"
  echo "RB_TOKENS: $(ls /tmp 2>/dev/null | grep "paperS_.*_${POD}" | tr '\n' ' ')"
  echo "RB_SLEEPERS: $(ps -eo args 2>/dev/null | grep "^sh -c " | grep "paperS-sleeper-.*-${POD}" | sed "s/.*paperS-sleeper-/paperS-sleeper-/" | tr '\n' ' ')"
  echo "RB_FAILMARKS: $(ls /tmp 2>/dev/null | grep "^paperS_FAIL_.*_${POD}\$" | tr '\n' ' ')"
}

netem_present() { tc qdisc show dev eth0 2>/dev/null | grep -q -E 'netem|prio'; }
nfilt() { tc filter show dev eth0 2>/dev/null | grep -c 'flowid 1:1'; }
rule_present() { iptables -S "$(ipt_chain "$1")" 2>/dev/null | grep -q -e "--comment paperS-$2"; }   # kind nonce
kind_rules() { iptables -S "$(ipt_chain "$1")" 2>/dev/null | grep -e "$(ipt_match "$1")" | grep 'paperS-'; }

wd_pids() {  # $1 = kind (netem | ipt<kind> | any), $2 = nonce (optional)
  if [ "$1" = any ]; then n="paperS-sleeper-"; else n="paperS-sleeper-$1-$POD"; fi
  ps -eo pid,args 2>/dev/null | awk -v n="$n" -v pod="-$POD" -v c="${2:-}" '
    $2 == "sh" && $3 == "-c" && index($0, n) {
      if (n == "paperS-sleeper-" && index($0, pod) == 0) next
      if (c != "" && index($0, " " c) == 0) next
      print $1 }'
}
wd_kill() { for p in $(wd_pids "$@"); do kill "$p" 2>/dev/null; done; }
wd_wait() { i=0; while [ $i -lt 5 ]; do [ -n "$(wd_pids "$1" "$2")" ] && return 0; sleep 1; i=$((i+1)); done; return 1; }

NETEM_WD='sleep "$DUR"
T=/tmp/paperS_netem_$POD
[ "$(cat "$T" 2>/dev/null)" = "$NONCE" ] || exit 0
i=0
while [ $i -lt 5 ]; do
  tc qdisc del dev eth0 root >/dev/null 2>&1
  if ! tc qdisc show dev eth0 2>/dev/null | grep -q -E "netem|prio"; then rm -f "$T"; exit 0; fi
  i=$((i+1)); sleep $((i*BK))
done
echo "$NONCE removal-failed" > /tmp/paperS_FAIL_netem_$POD
exit 1'

IPT_WD='sleep "$DUR"
T=/tmp/paperS_ipt${KIND}_$POD
[ "$(cat "$T" 2>/dev/null)" = "$NONCE" ] || exit 0
i=0
while [ $i -lt 5 ]; do
  iptables -D $SPEC >/dev/null 2>&1
  if ! iptables -S "$CHAIN" 2>/dev/null | grep -q -e "--comment paperS-$NONCE"; then rm -f "$T"; exit 0; fi
  i=$((i+1)); sleep $((i*BK))
done
echo "$NONCE removal-failed" > /tmp/paperS_FAIL_ipt${KIND}_$POD
exit 1'

ARMED=1
WDPID=""
wd_stop() { [ -n "$WDPID" ] && kill "$WDPID" 2>/dev/null; wd_kill "$@"; sleep 1; wd_kill "$@"; }
rollback() {
  case "$OP" in
    netem_on)
      rm -f "/tmp/paperS_netem_${POD}"; wd_stop netem "$NONCE"
      j=0; while netem_present && [ $j -lt 3 ]; do tc qdisc del dev eth0 root >/dev/null 2>&1; j=$((j+1)); done ;;
    ipt_on)
      rm -f "/tmp/paperS_ipt${KIND}_${POD}"; wd_stop "ipt$KIND" "$NONCE"
      j=0; while rule_present "$KIND" "$NONCE" && [ $j -lt 3 ]; do iptables -D $(ipt_spec "$KIND" "$NONCE") >/dev/null 2>&1; j=$((j+1)); done ;;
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
      ipt_on)   rule_present "$KIND" "$NONCE" && echo "ERR_ROLLBACK_RESIDUE ipt$KIND" ;;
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
    tc qdisc replace dev eth0 root handle 1: prio bands 3 priomap 2 2 2 2 2 2 2 2 2 2 2 2 2 2 2 2 || { echo ERR_TC_ROOT; exit 3; }
    tc qdisc replace dev eth0 parent 1:3 handle 30: netem delay "${DMS}ms" || { echo ERR_TC_NETEM; exit 3; }
    for port in 4318 4317; do
      tc filter add dev eth0 protocol ip parent 1: prio 1 u32 match ip protocol 6 0xff match ip dport $port 0xffff flowid 1:1 || { echo ERR_TC_FILTER; exit 3; }
    done
    echo "$NONCE" > "/tmp/paperS_netem_${POD}" || { echo ERR_TOKEN; exit 3; }
    POD="$POD" NONCE="$NONCE" DUR="$DUR" BK="$BK" setsid sh -c "$NETEM_WD" "paperS-sleeper-netem-$POD" "$NONCE" </dev/null >/dev/null 2>&1 &
    WDPID=$!
    wd_wait netem "$NONCE" || { echo ERR_WATCHDOG; exit 3; }
    { netem_present && [ "$(nfilt)" = 2 ] && [ "$(cat "/tmp/paperS_netem_${POD}" 2>/dev/null)" = "$NONCE" ]; } || { echo ERR_VERIFY; exit 3; }
    ARMED=1
    readback ;;
  netem_off)
    j=0; while netem_present && [ $j -lt 3 ]; do tc qdisc del dev eth0 root >/dev/null 2>&1; j=$((j+1)); done
    if netem_present; then echo "ERR_TC_DEL"; readback; exit 3; fi
    rm -f "/tmp/paperS_netem_${POD}"; wd_kill netem
    readback ;;
  ipt_on)
    KIND=$1; NONCE=$2; DUR=$3
    [ "$(ipt_chain "$KIND")" = BAD ] && { echo "ERR_KIND $KIND"; exit 4; }
    if [ -n "$(kind_rules "$KIND")" ]; then echo "ERR_PREEXISTING_RULE kind=$KIND"; readback; exit 3; fi
    ARMED=0
    iptables -I $(ipt_spec "$KIND" "$NONCE" | sed 's/^\([A-Z]*\) /\1 1 /') || { echo ERR_IPT_ADD; exit 3; }
    echo "$NONCE" > "/tmp/paperS_ipt${KIND}_${POD}" || { echo ERR_TOKEN; exit 3; }
    POD="$POD" NONCE="$NONCE" DUR="$DUR" KIND="$KIND" CHAIN="$(ipt_chain "$KIND")" SPEC="$(ipt_spec "$KIND" "$NONCE")" BK="$BK" \
      setsid sh -c "$IPT_WD" "paperS-sleeper-ipt$KIND-$POD" "$NONCE" </dev/null >/dev/null 2>&1 &
    WDPID=$!
    wd_wait "ipt$KIND" "$NONCE" || { echo ERR_WATCHDOG; exit 3; }
    { rule_present "$KIND" "$NONCE" && [ "$(cat "/tmp/paperS_ipt${KIND}_${POD}" 2>/dev/null)" = "$NONCE" ]; } || { echo ERR_VERIFY; exit 3; }
    ARMED=1
    readback ;;
  ipt_off)
    KIND=$1
    [ "$(ipt_chain "$KIND")" = BAD ] && { echo "ERR_KIND $KIND"; exit 4; }
    j=0
    while [ -n "$(kind_rules "$KIND")" ] && [ $j -lt 3 ]; do
      kind_rules "$KIND" | sed 's/^-A /-D /' | while read -r spec; do eval "iptables $spec" >/dev/null 2>&1; done
      j=$((j+1))
    done
    if [ -n "$(kind_rules "$KIND")" ]; then echo "ERR_IPT_DEL kind=$KIND"; readback; exit 3; fi
    rm -f "/tmp/paperS_ipt${KIND}_${POD}"; wd_kill "ipt$KIND"
    readback ;;
  reap)
    if netem_present || (iptables -S INPUT; iptables -S OUTPUT) 2>/dev/null | grep -q 'paperS-'; then echo "ERR_REAP_RESIDUE"; readback; exit 3; fi
    wd_kill any
    for f in $(ls /tmp 2>/dev/null | grep "^paperS_FAIL_.*_${POD}\$"); do echo "ERR_FAILMARK_CLEARED $f: $(cat "/tmp/$f" 2>/dev/null)"; done
    for f in $(ls /tmp 2>/dev/null | grep "^paperS_.*_${POD}\$"); do rm -f "/tmp/$f"; done
    readback ;;
  *)
    echo "ERR_OP $OP"; exit 4 ;;
esac
exit 0
