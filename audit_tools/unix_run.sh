#!/bin/sh
# Private, fresh work directory only. This produces a local preview, never a git push.
set -eu
umask 077
cd "$(dirname "$0")/.."
if [ "$#" != 2 ] || [ "$1" != "--online" ]; then
    echo "Usage: sh audit_tools/unix_run.sh --online /absolute/path/to/new-run" >&2
    exit 2
fi
work=$2
case "$work" in /*) ;; *) echo "Use an absolute path" >&2; exit 2;; esac
if [ -e "$work" ]; then
    echo "A new work directory is required" >&2
    exit 2
fi
python3 -m audit_tools.collect --out "$work" --online
python3 -m audit_tools.catalog_probe --configs "$work/upstream" --matrix audit/resources.csv \
    --out "$work/metadata" --online --keep-bodies
python3 -m audit_tools.live_probe --configs "$work/upstream" --out "$work/livecheck" --online --keep-bodies
python3 -m audit_tools.unix_probe "$work" --online
python3 -m audit_tools.unix_manifest "$work" --online
python3 -m audit_tools.shortlist "$work" --limit "${LIMIT:-100}"
printf 'Local preview and tables in %s/shortlist\n' "$work"
