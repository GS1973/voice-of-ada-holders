#!/bin/bash
# Tests of wait_memory.sh (the wait for the memory margin on the db-sync VM), with a
# stand-in for ssh that answers from a queue file, one line per call; the last line stays.
# The same file and the same tests as in bkind-poollist.
# Run: tests/test_wait_memory.sh   (exit 0 when every test passes)
set -uo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROOT="$(dirname "$HERE")"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
cat > "$T/bin/ssh" <<'EOF'
#!/bin/bash
echo "$*" >> "$STUB/ssh_calls"
q="$STUB/mem_queue"
a="$(head -n 1 "$q")"
if [ "$(wc -l < "$q")" -gt 1 ]; then sed -i 1d "$q"; fi
if [ "$a" = ERR ]; then exit 255; fi
echo "$a"
EOF
chmod +x "$T/bin/ssh"
export STUB="$T"
export PATH="$T/bin:$PATH"

GB=$((1024 * 1024))
pass=0; fail=0
check() {  # name, expected, actual, [needle, haystack]
    local name="$1" want="$2" got="$3"
    if [ "$want" != "$got" ]; then echo "FAIL $name: got $got, expected $want"; fail=$((fail + 1)); return; fi
    if [ $# -ge 5 ] && ! grep -qF -- "$4" <<< "$5"; then echo "FAIL $name: output lacks '$4': $5"; fail=$((fail + 1)); return; fi
    echo "ok   $name"; pass=$((pass + 1))
}
calls() { if [ -f "$T/ssh_calls" ]; then wc -l < "$T/ssh_calls"; else echo 0; fi; }
mem() { rm -f "$T/ssh_calls"; printf '%s\n' "$@" > "$T/mem_queue"; }

# wait_memory.sh <host> <margin GB> <seconds between readings> <seconds at most>
mem $((13 * GB))
out="$("$ROOT/wait_memory.sh" vm 12 1 5 2>&1)"; rc=$?
check "enough at once starts at once" 0 $rc
check "enough at once reads once" 1 "$(calls)"
check "enough at once says nothing" "" "$out"

mem $((12 * GB))
"$ROOT/wait_memory.sh" vm 12 1 5 >/dev/null 2>&1; check "exactly the margin is enough" 0 $?

mem $((12 * GB - 1)) $((12 * GB))
"$ROOT/wait_memory.sh" vm 12 1 5 >/dev/null 2>&1; rc=$?
check "one kB under the margin waits" 0 $rc
check "one kB under the margin reads twice" 2 "$(calls)"

mem $((11 * GB)) $((11 * GB)) $((15 * GB))
out="$("$ROOT/wait_memory.sh" vm 12 1 10 2>&1)"; rc=$?
check "below, then enough: starts" 0 $rc "after waiting" "$out"
check "below, then enough: says it waits" 0 $rc "has 11 GB available, below 12 GB; waiting" "$out"
check "below, then enough: three readings" 3 "$(calls)"

mem $((11 * GB))
out="$("$ROOT/wait_memory.sh" vm 12 1 2 2>&1)"; rc=$?
check "below for the whole wait fails" 1 $rc "giving up" "$out"
check "below for the whole wait: three readings in two seconds" 3 "$(calls)"
out="$("$ROOT/wait_memory.sh" vm 12 1 2 2>/dev/null)"
if grep -qF "giving up" <<< "$out"; then on_stdout=yes; else on_stdout=no; fi
check "the failure goes to stderr, not stdout" no "$on_stdout"

mem ERR $((14 * GB))
"$ROOT/wait_memory.sh" vm 12 1 5 >/dev/null 2>&1; check "unreadable, then enough: starts" 0 $?

mem ERR
out="$("$ROOT/wait_memory.sh" vm 12 1 1 2>&1)"; rc=$?
check "unreadable for the whole wait fails" 1 $rc "cannot be read" "$out"

mem ""
"$ROOT/wait_memory.sh" vm 12 1 1 >/dev/null 2>&1; check "an empty answer is not enough" 1 $?

echo "$pass passed, $fail failed"
[ "$fail" = 0 ]
