#!/bin/sh
# One bounded job for a human or a scheduler. All private state stays outside Git.
set -eu
umask 077
cd "$(dirname "$0")/.."
root=${X3_HOME:-"$HOME/.local/share/tvbox-x3"}
mkdir -p "$root/runs"
exec 9>"$root/job.lock"
flock -n 9 || { echo '另一轮 X3 任务正在运行' >&2; exit 1; }
run=$(mktemp -d "$root/runs/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
echo "任务目录 $run"
mode=${1:-preview}
if [ "$#" -gt 0 ]; then shift; fi
case "$mode" in
  patrol|cycle)
    python3 -m unix_tvbox.patrol --state "$root/state" --out "$run/patrol" --ledger audit --online
    if [ "$mode" = patrol ]; then exit 0; fi
    ;;
  preview|publish) ;;
  *) echo '用法 sh unix_tvbox/x3.sh preview|publish|patrol|cycle' >&2; exit 2 ;;
esac
# The named modes control publication. Avoid flags which could change their meaning.
for option in "$@"; do
  case "$option" in
    --input|--own|--media-host|--workers) ;;
    -*) echo '仅允许 --input、--own、--media-host 和 --workers' >&2; exit 2 ;;
  esac
done
if [ "$mode" != preview ]; then set -- "$@" --push; fi
if [ "$mode" = cycle ] && [ "${X3_RETIRE_CONFIRMED:-0}" = 1 ]; then set -- "$@" --retire-confirmed; fi
if [ -n "${X3_EMULATOR:-}" ]; then set -- "$@" --emulator "$X3_EMULATOR"; fi
exec python3 -m unix_tvbox.pipeline --reviewed --state "$root/state" --out "$run/conversion" --ledger audit --online "$@"
