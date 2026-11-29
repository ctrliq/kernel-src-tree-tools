#!/bin/sh
set -e

KSELFTEST_LOG_DIR=${KSELFTEST_LOG_DIR:-../kselftest-logs}

# So we can detect what version of Rocky we are running on
. /etc/os-release

if [ ! -f .config ] ; then
    echo "No .config found.  Please configure before testing"
    exit 1
fi

usage() {
    echo "Usage: $0 [-v|--verbose] [runs]"
    echo "  -v, --verbose  print full build and kselftest output"
    echo "                 (logs are always written to $KSELFTEST_LOG_DIR as well)"
}

verbose=0
runs=1

while [ $# -gt 0 ] ; do
    case $1 in
        -v|--verbose) verbose=1 ;;
        -h|--help) usage; exit 0 ;;
        -*) usage; exit 1 ;;
        *) runs=$1 ;;
    esac
    shift
done

run_kselftest() {
    mkdir -p "$KSELFTEST_LOG_DIR"

    make -C tools/bpf/bpftool -j$(nproc) V=$verbose

    make -j$(nproc) V=$verbose samples/bpf/

    BPFTOOL=$(pwd)/tools/bpf/bpftool/bpftool
    KSELFTEST_PATH=/var/kselftests

    make -C tools/testing/selftests -j$(nproc) V=$verbose FORCE_TARGETS=1 SKIP_TARGETS="$SKIP_TARGETS" INSTALL_PATH="$KSELFTEST_PATH" install

    for run in $(seq 1 $runs) ; do
        log="$KSELFTEST_LOG_DIR/selftest-$(uname -r)-$run.log"
        if [ $verbose -eq 1 ] ; then
            "$KSELFTEST_PATH/run_kselftest.sh" | tee "$log"
        else
            "$KSELFTEST_PATH/run_kselftest.sh" --summary || true
            mv "$KSELFTEST_PATH/output.log" "$log"
        fi
    done
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"$SCRIPT_DIR/kernel_install_dep.sh"

case $(uname -r) in
    *3.10.0*)
        echo
        echo "Running 3.10.0 kselftests"
        echo
        SKIP_TARGETS=""
        ;;
    *4.18.0*)
        echo
        echo "Running 4.18.0 kselftests"
        echo
        SKIP_TARGETS=""
        ;;
    *5.14.0*)
        echo
        echo "Running 5.14.0 kselftests"
        echo
        SKIP_TARGETS="lkdtm proc pidfd"
        ;;
    *6.12.*|\
    *6.18.*)
        echo
        echo "Running 6.12/6.18 kselftests"
        echo
        SKIP_TARGETS="lkdtm net/forwarding"
        ;;
    *)
        echo
        echo "Warning: Unknown kernel version ($(uname -r)). No kselftest targets defined."
        exit 1
        ;;
esac

run_kselftest
