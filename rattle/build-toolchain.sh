#!/bin/bash
# Builds Rattle's compiler with its prover, in parts that each fit into one GitHub job.
#
# build-toolchain.sh FOLDER PART, with Rattle's repository in FOLDER. The parts are:
#   prepare   AnTT, the proof checker, and the generated sources (stage 0 of Rattle's bootstrap.sh)
#   first     a first compiler, which AnTT builds (stage 1). It continues where it last stopped.
#   full      the whole compiler, which the first one builds (stage 2)
# Rattle's stages 3 to 5 only make the compiler itself faster, so they are left out.
set -euo pipefail

cd "$1/rattle"
source bootstrap/steps.sh
mkdir -p build/stage{1,2}
# AnTT trusts its cache, so it belongs to this build alone.
export ANTT_CACHE_DIR=$PWD/build/stage1/antt-cache

case $2 in
prepare)
    build_antt
    generate_sources
    bootstrap/mounts/generate.sh
    ;;
first)
    [ -e build/stage1/bootstrap ] || compile_with_antt build/stage1/bootstrap
    ;;
full)
    compile_with_prover build/stage1/bootstrap build/stage2
    build_image
    link build/stage1/bootstrap build/stage2 rattle --image "$image"
    install build/stage2/rattle build/rattle
    sha256sum build/rattle
    ;;
*)
    echo "error: there is no part $2" >&2
    exit 2
    ;;
esac
