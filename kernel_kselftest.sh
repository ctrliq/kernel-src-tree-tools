#!/bin/sh
set -e

readonly KSELFTEST_LOG_DIR=${KSELFTEST_LOG_DIR:-../kselftest-logs}
readonly KSELFTEST_PATH=/var/kselftests
readonly BPFTOOL=./tools/bpf/bpftool/bpftool

usage() {
    echo "Usage: $0 [-v|--verbose] [-T|--timed] [-s|--strict] [--skip-dependency-install] [runs]"
    echo "  -v, --verbose  print full build and kselftest output"
    echo "                 (logs are always written to $KSELFTEST_LOG_DIR as well)"
    echo "  -T, --timed    print the time spent on each test"
    echo "  -s, --strict   fail if any selftest target fails to build (FORCE_TARGETS=1)"
    echo "  --skip-dependency-install"
    echo "                 do not run kernel_install_dep.sh before building"
}

verbose=0
timed_opt=
force_targets=
skip_deps=0
runs=1

while [ $# -gt 0 ] ; do
    case $1 in
        -v|--verbose) verbose=1 ;;
        -T|--timed) timed_opt=--timed ;;
        -s|--strict) force_targets=1 ;;
        --skip-dependency-install) skip_deps=1 ;;
        -h|--help) usage; exit 0 ;;
        -*) usage; exit 1 ;;
        *) runs=$1 ;;
    esac
    shift
done

if [ ! -f .config ] ; then
    echo "No .config found.  Please configure before testing"
    exit 1
fi

# So we can detect what version of Rocky we are running on
. /etc/os-release

install_kselftest() {

    mkdir -p "$KSELFTEST_LOG_DIR"

    make headers_install

    make -C tools/bpf/bpftool -j$(nproc) V=$verbose

    make -j$(nproc) samples/bpf/ V=$verbose

    make -C tools/testing/selftests -j$(nproc) install \
	    V=$verbose \
	    FORCE_TARGETS=$force_targets \
	    SKIP_TARGETS="$SKIP_TARGETS" \
	    INSTALL_PATH="$KSELFTEST_PATH"
}

run_kselftest() {

    if [ -n "$timed_opt" ] &&
      ! "$KSELFTEST_PATH/run_kselftest.sh" -h | grep -q -- --timed; then
        echo "kselftest runner does not support -T/--timed" >&2
        exit 1
    fi

    for run in $(seq 1 $runs) ; do
        local log="$KSELFTEST_LOG_DIR/selftest-$(uname -r)-$run.log"
        if [ $verbose -eq 1 ] ; then
            "$KSELFTEST_PATH/run_kselftest.sh" $timed_opt | tee "$log"
        else
            # There's an upstream bug where if you set summary=1, the full log,
	    # which is supposed to be at output.log, won't contain the ok/not ok
	    # lines. This should be fixed upstream, but for now we append the stdout
	    # to output.log as well to capture everything.
            "$KSELFTEST_PATH/run_kselftest.sh" --summary $timed_opt | tee -a "$KSELFTEST_PATH/output.log"
            mv "$KSELFTEST_PATH/output.log" "$log"
        fi
    done
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ $skip_deps -eq 0 ] ; then
    "$SCRIPT_DIR/kernel_install_dep.sh"
fi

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
    *6.12.*)
        echo
        echo "Running 6.12 kselftests"
        echo
        SKIP_TARGETS="lkdtm net/forwarding"
        ;;
    *6.18.*)
        echo
        echo "Running 6.18 kselftests"
        echo
        SKIP_TARGETS="lkdtm net/forwarding"
        ;;
    *)
        echo
        echo "Warning: Unknown kernel version ($(uname -r)). No kselftest targets defined."
        exit 1
        ;;
esac

if ! grep -q '^CONFIG_LIVEPATCH=y' .config ; then
    echo "CONFIG_LIVEPATCH is not enabled in .config, skipping livepatch kselftests"
    SKIP_TARGETS="$SKIP_TARGETS livepatch"
fi

install_kselftest
run_kselftest
