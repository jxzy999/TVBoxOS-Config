#!/bin/sh
# Extend a completed Unix snapshot using static data only. Never run third-party code.
set -eu
umask 077
cd "$(dirname "$0")/.."
if [ "$#" != 2 ] || [ "$1" != "--online" ]; then
    echo "Usage: sh audit_tools/unix_plugins.sh --online /absolute/path/to/completed-unix-run" >&2
    exit 2
fi
work=$2
case "$work" in /*) ;; *) echo "Use an absolute path" >&2; exit 2;; esac
for file in upstream/duo.json packages.json unix-probe/summary.json unix-probe/hls.json shortlist/summary.json; do
    if [ ! -f "$work/$file" ]; then
        echo "Missing input $file. Complete the base Unix run first." >&2
        exit 2
    fi
done
for output in extra-vod python-dex configs bili templates origins unix-results plugins.tsv; do
    if [ -e "$work/$output" ] || [ -L "$work/$output" ]; then
        echo "Output already exists: $output. Use a new run directory." >&2
        exit 2
    fi
done

report=$work/plugins.tsv
printf 'stage\tstatus\n' > "$report"
failed=0
run_stage() {
    stage=$1
    shift
    # Separate workers in adjacent phases may use the same origin.
    if [ "$stage" != unix-results ]; then
        sleep 1
    fi
    if python3 -m "$@"; then
        printf '%s\tOK\n' "$stage" >> "$report"
    else
        printf '%s\tFAILED\n' "$stage" >> "$report"
        failed=1
        return 1
    fi
}

# Keep completed results when an independent stage fails. Exit non-zero at the end.
if [ -n "${DEX_CACHE:-}" ]; then
    run_stage python-dex audit_tools.unix_dex "$DEX_CACHE" "$work/python-dex" || :
fi
run_stage extra-vod audit_tools.extra_vod "$work" "$work/extra-vod" --online || :
if run_stage configs audit_tools.origin_probe "$work" --fetch-configs --out "$work/configs" --online; then
    run_stage bili audit_tools.unix_bili "$work" "$work/configs" "$work/bili" --online || :
    if python3 -c 'from lxml import html'; then
        run_stage templates audit_tools.template_probe "$work" --configs "$work/configs" \
            --out "$work/templates" --online || :
    else
        printf 'templates\tMISSING_LXML\n' >> "$report"
        failed=1
    fi
    set -- --configs "$work/configs"
else
    printf 'bili\tSKIPPED_CONFIGS\ntemplates\tSKIPPED_CONFIGS\n' >> "$report"
    set --
fi
run_stage origins audit_tools.origin_probe "$work" "$@" --out "$work/origins" --online || :
run_stage unix-results audit_tools.unix_results "$work" "$work/unix-results" || :
printf 'Static rule checks in %s\n' "$report"
exit "$failed"
