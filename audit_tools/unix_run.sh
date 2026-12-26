#!/bin/sh
# Private, fresh work directory only. This produces a local preview, never a git push.
set -eu
umask 077
cd "$(dirname "$0")/.."
if [ "$#" != 2 ] || [ "$1" != "--online" ]; then
    echo "Usage: [PLUGINS=1] sh audit_tools/unix_run.sh --online /absolute/path/to/new-run" >&2
    exit 2
fi
work=$2
case ${PLUGINS:-0} in 0|1) ;; *) echo "PLUGINS must be 0 or 1" >&2; exit 2;; esac
case "$work" in /*) ;; *) echo "Use an absolute path" >&2; exit 2;; esac
if [ -e "$work" ]; then
    echo "A new work directory is required" >&2
    exit 2
fi
python3 -m audit_tools.collect --out "$work" --online
# After collection we have the site inventory. If a base check refuses a changed
# target, preserve that failure and produce a missing-stage report without further requests.
base_check() {
    python3 -m "$@" || {
        code=$?
        if [ "${PLUGINS:-0}" = 1 ]; then
            printf 'stage\tstatus\n%s\tFAILED\n' "$1" > "$work/plugins.tsv"
            python3 -m audit_tools.unix_results "$work" "$work/unix-results" || :
        fi
        exit "$code"
    }
}
base_check audit_tools.catalog_probe --configs "$work/upstream" --matrix audit/resources.csv \
    --out "$work/metadata" --online --keep-bodies
base_check audit_tools.live_probe --configs "$work/upstream" --out "$work/livecheck" --online --keep-bodies
base_check audit_tools.unix_probe "$work" --online
base_check audit_tools.unix_manifest "$work" --online
base_check audit_tools.shortlist "$work" --limit "${LIMIT:-100}"
printf 'Local preview and tables in %s/shortlist\n' "$work"
if [ "${PLUGINS:-0}" = 1 ]; then
    sh audit_tools/unix_plugins.sh --online "$work"
fi
