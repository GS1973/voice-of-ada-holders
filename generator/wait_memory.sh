#!/bin/bash
# Wait for the memory margin on the db-sync VM, instead of giving up for the day.
#   wait_memory.sh <ssh host> <margin in GB> <seconds between readings> <seconds to wait at most>
# Reads MemAvailable on the host. Exit 0 as soon as it is at or above the margin.
# Exit 1 when it stayed below the margin, or could not be read, for the whole wait.
#
# Why a wait: the margin is missing for hours after an epoch boundary or after a
# restart of db-sync, and comes back by itself (2026-12-01: 11 GB at 05:30 UTC,
# 15 GB at 06:10, 22 GB at 07:20). Until that day the run stopped at the first
# reading with exit 0, and the website silently kept the list of the day before.
set -uo pipefail
if [ $# -ne 4 ]; then
    echo "usage: wait_memory.sh <ssh host> <margin GB> <seconds between readings> <seconds at most>" >&2
    exit 2
fi
host="$1"; min_gb="$2"; poll="$3"; max="$4"
min_kb=$((min_gb * 1024 * 1024))
waited=0
said=0
while :; do
    kb="$(ssh "$host" "awk '/MemAvailable/{print \$2}' /proc/meminfo" 2>/dev/null)" || kb=""
    if [[ "$kb" =~ ^[0-9]+$ ]]; then
        if [ "$kb" -ge "$min_kb" ]; then
            if [ "$waited" -gt 0 ]; then
                echo "db-sync VM has $((kb / 1024 / 1024)) GB available after waiting $((waited / 60)) min; starting"
            fi
            exit 0
        fi
        state="has $((kb / 1024 / 1024)) GB available, below ${min_gb} GB"
    else
        state="cannot be read"
    fi
    if [ "$waited" -ge "$max" ]; then
        echo "db-sync VM $state after waiting $((waited / 60)) min; giving up" >&2
        exit 1
    fi
    if [ "$said" = 0 ]; then
        echo "db-sync VM $state; waiting, at most $((max / 60)) min"
        said=1
    fi
    sleep "$poll"
    waited=$((waited + poll))
done
