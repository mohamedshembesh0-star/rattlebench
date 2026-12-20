#!/usr/bin/env bash
# Run only in a fresh checkout of the pinned upstream tree.
set -euo pipefail
cd upstream/rattle
source bootstrap/steps.sh
export ANTT_CACHE_DIR=$PWD/build/stage1/antt-cache
export JOBS=3
mkdir -p build/stage{1..5}
case "$1" in
  reference)
    if [[ ! -x build/cargo/release/antt ]]; then
      build_antt
    fi
    generate_sources
    bootstrap/mounts/generate.sh
    compile_with_antt build/stage1/bootstrap
    test -x build/stage1/bootstrap
    ;;
  selfhost)
    test -x build/stage1/bootstrap
    # The upstream image builder uses an offline Cargo invocation.
    (cd ../antt && cargo fetch --locked --target "$musl")
    bootstrap/mounts/generate.sh
    # Keep upstream's compilation, linking and byte-for-byte comparison verbatim.
    grep -q '^echo "Stage 2"$' bootstrap.sh
    sed -n '/^echo "Stage 2"$/,$p' bootstrap.sh > build/selfhost.sh
    source build/selfhost.sh
    test -x build/rattle
    ;;
  *) exit 2 ;;
esac
