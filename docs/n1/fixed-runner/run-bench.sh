#!/usr/bin/env bash
# Run from the pre-provisioned, reviewed integration checkout.
set -euo pipefail
umask 077

if [[ $# != 1 ]]; then
    printf 'Usage: bash run-bench.sh NEW_PRIVATE_DIRECTORY\n' >&2
    exit 2
fi
if [[ $(uname -s) != Linux || -z ${JOE_NAMED_HOST:-} || $(hostname) != "$JOE_NAMED_HOST" ]]; then
    echo 'Run on the Linux host designated by Joe. Check JOE_NAMED_HOST.' >&2
    exit 2
fi
packet=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
(cd -- "$packet" && sha256sum --check SHA256SUMS)
if [[ -L "$1" ]]; then
    printf 'Choose a new output directory, free of symlinks.\n' >&2
    exit 2
fi
output=$(realpath -m -- "$1")
checkout=$(git rev-parse --show-toplevel)
cd -- "$checkout"
candidate=$(git rev-parse HEAD)
if [[ "$output" == "$checkout" || "$output" == "$checkout/"* ]]; then
    printf 'Keep the private output outside the checkout.\n' >&2
    exit 2
fi
check_revision() {
    local current changes
    current=$(git rev-parse HEAD)
    changes=$(git status --porcelain)
    if [[ "$current" != "$candidate" || -n "$changes" ]]; then
        printf 'Use a clean integrated checkout and keep it fixed during measurement.\n' >&2
        exit 2
    fi
}
check_revision
git merge-base --is-ancestor 19cf7caeca5fe41788a93a7069b1444061490a49 "$candidate"
for file in bench/{candidate.json,fixed_host.py,navigation.py,walk_forward.py} \
    .venv/bin/python frontend/node_modules/@playwright/test/cli.js
do
    if [[ ! -f "$file" ]]; then
        printf 'Missing integrated harness or dependency: %s\n' "$file" >&2
        exit 2
    fi
done
unset PYTHONPATH VIRTUAL_ENV KRELLBOT_HISTORY_PROBES KRELLBOT_BENCH_RESULTS
export UV_OFFLINE=1 UV_NO_SYNC=1 NPM_CONFIG_OFFLINE=true KRELLBOT_ENABLE_LIVE=0
export PYTHON_KEYRING_BACKEND=tests.fakes.fake_keyring.FakeKeyring
mkdir -- "$output"
printf '%s\n' "$candidate" >"$output/revision.txt"
export TMPDIR="$output/scratch" KRELLBOT_HOME="$output/paper-home"
mkdir -- "$TMPDIR" "$KRELLBOT_HOME"

# Keep independent observations even when an earlier gate misses.
failed=0
measure() {
    local module=$1 result
    shift
    check_revision
    printf 'Collecting %s\n' "$module"
    if .venv/bin/python -m "bench.$module" "$@" >"$output/$module.log" 2>&1; then
        result=0
    else
        result=$?
        failed=1
        printf '%s failed, see %s/%s.log\n' "$module" "$output" "$module" >&2
    fi
    printf '%s %d\n' "$module" "$result" >>"$output/status.txt"
}
measure fixed_host "$output/matched" --candidate "$candidate"
measure navigation "$output/navigation.json"
measure walk_forward "$output/walk-forward.json"
check_revision
(cd -- "$output" && find . -maxdepth 2 -type f -name '*.json' -print0 | sort -z | xargs -0 -r sha256sum >SHA256SUMS)
exit "$failed"
