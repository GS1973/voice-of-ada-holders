#!/usr/bin/env python3
"""The Voice of ADA Holders: control of the selective eligibility run against db-sync.

    TVOAH_DSN=... python3 tests/elig_equivalence.py

Needs db-sync (the same tunnel and DSN as run_tally.sh). In ONE transaction
(the snapshot of connect(), so both sides read the same state) it

  1. fetches the whole list the way every run did until 2026-12-02 (all keys
     with their reg_tx, and all reg_tx) and builds from it the 4096 files and,
     per governance action, the number of wallets registered before it;
  2. lets the new code write the files into an empty directory, and holds
     every file against (1), byte for byte;
  3. damages files in that directory in six ways (one removed, one that is no
     JSON, one with a changed number, one with a key too many, one with a key
     too few, one written in another layout) and lets the new code run again:
     exactly those six must be rewritten, and every file must again equal (1);
  4. holds registered_before() against bisecting the full list, for every
     action and for points below, between and above all registrations.

It writes nothing outside a temporary directory and prints PASS or FAIL per
step; exit 1 on any FAIL. It pulls the full list once (about 150 MB out of
the db-sync VM), so it is a control to run by hand after a change here, not
part of a timer.
"""
import json
import os
import shutil
import sys
import tempfile
from bisect import bisect_left

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import tally  # noqa: E402

fails = 0


def check(ok, text):
    global fails
    print(('PASS  ' if ok else 'FAIL  ') + text)
    if not ok:
        fails += 1


def files_equal(directory, expected):
    bad = []
    for name, body in expected.items():
        try:
            with open(os.path.join(directory, name + '.json'), 'rb') as f:
                if f.read() != body:
                    bad.append(name)
        except OSError:
            bad.append(name)
    extra = sorted(set(os.listdir(directory)) - {n + '.json' for n in expected})
    return bad, extra


def main():
    cur = tally.connect(timeout_min=10)
    tip_block, tip_epoch, tip_time, tip_tx, tip_slot = tally.pin_tip(cur)
    tally.live_credentials(cur, tip_tx)
    print(f"at block {tip_block}, epoch {tip_epoch}")

    # 1. the old way: everything over the wire
    rows = tally.q(cur, """
        select encode(sa.hash_raw, 'hex'), l.reg_tx
        from live l join stake_address sa on sa.id = l.addr_id""")
    reg_txs = [r[0] for r in tally.q(cur, "select reg_tx from live order by reg_tx")]
    shards = {}
    for raw, reg_tx in rows:
        h = raw[2:]
        shards.setdefault(h[:tally.ELIG_PREFIX], {})[h[tally.ELIG_PREFIX:]] = reg_tx
    expected = {}
    for n in range(16 ** tally.ELIG_PREFIX):
        name = f'{n:0{tally.ELIG_PREFIX}x}'
        expected[name] = (json.dumps(shards.get(name, {}), sort_keys=True, separators=(',', ':')) + '\n').encode()
    print(f"full list: {len(rows)} keys, {len(expected)} files, {sum(len(b) for b in expected.values())} bytes")

    work = tempfile.mkdtemp(prefix='elig-equivalence-')
    try:
        # 2. the new way, from an empty directory
        tally.ELIG_DIR = os.path.join(work, 'elig')
        total, changed = tally.eligibility_shards(cur)
        bad, extra = files_equal(tally.ELIG_DIR, expected)
        check(total == len(rows), f"empty start: {total} keys counted, the full list holds {len(rows)}")
        check(changed == len(expected), f"empty start: {changed} files written of {len(expected)}")
        check(not bad and not extra, f"empty start: {len(bad)} files differ from the full list, {len(extra)} extra")

        # a second run on the same state writes nothing
        total, changed = tally.eligibility_shards(cur)
        check(changed == 0, f"second run: {changed} files written (0 expected)")

        # 3. six kinds of damage
        full = [n for n in sorted(expected) if len(shards.get(n, {})) >= 2]
        victims = full[10], full[500], full[1000], full[2000], full[3000], full[4000]

        def path(n):
            return os.path.join(tally.ELIG_DIR, n + '.json')

        os.remove(path(victims[0]))
        with open(path(victims[1]), 'wb') as f:
            f.write(b'this is no JSON\n')
        d = dict(shards[victims[2]]); k = sorted(d)[0]; d[k] += 1
        with open(path(victims[2]), 'wb') as f:
            f.write(tally.shard_body(d))
        d = dict(shards[victims[3]]); d['f' * len(next(iter(d)))] = 1
        with open(path(victims[3]), 'wb') as f:
            f.write(tally.shard_body(d))
        d = dict(shards[victims[4]]); del d[sorted(d)[-1]]
        with open(path(victims[4]), 'wb') as f:
            f.write(tally.shard_body(d))
        with open(path(victims[5]), 'wb') as f:      # the same keys, another layout
            f.write((json.dumps(shards[victims[5]], sort_keys=True, indent=1) + '\n').encode())
        bad, _ = files_equal(tally.ELIG_DIR, expected)
        check(sorted(bad) == sorted(victims), f"damage: {len(bad)} files now differ (6 damaged)")
        total, changed = tally.eligibility_shards(cur)
        bad, extra = files_equal(tally.ELIG_DIR, expected)
        check(changed == 6, f"after damage: {changed} files rewritten (6 expected)")
        check(not bad and not extra, f"after damage: {len(bad)} files differ from the full list, {len(extra)} extra")
        check(total == len(rows), f"after damage: {total} keys counted, the full list holds {len(rows)}")

        # 4. the counts per action, and at the edges
        points = [r[0] for r in tally.q(cur, """
            select distinct tx_id from gov_action_proposal where tx_id <= %(t)s""", {'t': tip_tx})]
        edges = [0, reg_txs[0], reg_txs[0] + 1, reg_txs[len(reg_txs) // 2], reg_txs[-1], reg_txs[-1] + 1, tip_tx + 1]
        before, registered = tally.registered_before(cur, points + edges)
        wrong = [x for x in points + edges if before[x] != bisect_left(reg_txs, x)]
        check(registered == len(reg_txs), f"registered: {registered}, the full list holds {len(reg_txs)}")
        check(not wrong, f"registered before: {len(points)} actions and {len(edges)} edge points, {len(wrong)} differ from bisecting the full list")
        before, registered = tally.registered_before(cur, [])
        check(before == {} and registered == len(reg_txs), "registered before, no points: only the total")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print('ALL PASS' if not fails else f'{fails} FAILED')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
