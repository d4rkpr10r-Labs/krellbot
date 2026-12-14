#!/bin/sh
set -eu
runner=609bc7441f15266d8e5db9506dabe9ffc7122869
out=${1:-Krellbot-fixed-runner-source.zip}
[ "$#" -le 1 ] || { echo 'Usage: sh docs/n1/build-fixed-runner-source.sh [output.zip]' >&2; exit 2; }
git cat-file -e "$runner^{commit}"
git cat-file -e "$runner:bench/fixed_host.py"
git cat-file -e "$runner:bench/fixed-runner.md"
(set -C; git archive --format=zip --prefix=Krellbot-fixed-runner-source/ "$runner" bench/ > "$out")
sha256sum "$out"
