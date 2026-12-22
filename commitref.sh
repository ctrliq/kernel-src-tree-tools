#!/bin/bash
# Print kernel-style commit references: <sha> ("<subject>")
#
# The sha is abbreviated to 12 characters, or longer if 12 is ambiguous
# in the repository.

set -euo pipefail

usage() {
	echo "Usage: $(basename "$0") [-C <repo>] <commit>..." >&2
	exit 1
}

repo=.
if [[ "${1:-}" == "-C" ]]; then
	[[ $# -ge 2 ]] || usage
	repo=$2
	shift 2
fi
[[ $# -ge 1 ]] || usage

rc=0
for commit in "$@"; do
	# %h honours --abbrev as a minimum and extends it until unique
	git -C "$repo" log -1 --abbrev=12 --format='%h ("%s")' \
		"$commit" -- || rc=1
done
exit $rc
