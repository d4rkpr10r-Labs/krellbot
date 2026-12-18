#!/usr/bin/env bash
# Build a portable folder from the versioned handoff files.
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: bash build-package.sh NEW_OUTPUT_DIRECTORY\n' >&2
    exit 2
fi

handoff_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
archive_evidence="$handoff_dir/../measurements/10f154fd.json"
output_dir=$1

# Verify before creating the destination. The historical evidence is shared
# with the reports and only copied into the portable folder at build time.
(
    cd -- "$handoff_dir"
    sha256sum --check SHA256SUMS
)
umask 077
mkdir -- "$output_dir"
cp -- "$handoff_dir/run-bench.sh" "$handoff_dir/README.md" "$handoff_dir/check-10f154fd.bundle" \
    "$handoff_dir/bench-inverse.bundle" "$handoff_dir/draft-setup.bundle" "$handoff_dir/historical-dry-run.json" \
    "$archive_evidence" "$output_dir/"
(
    cd -- "$output_dir"
    sed 's|  ../measurements/10f154fd.json$|  10f154fd.json|' \
        "$handoff_dir/SHA256SUMS" >SHA256SUMS
    sha256sum --check SHA256SUMS
)
