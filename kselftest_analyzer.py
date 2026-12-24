#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
#
# Summarise the per-test run time of a kselftest run.
#
# When run_kselftest.sh is given -T/--timed, the runner prints a
# diagnostic line with the elapsed time right before each result line:
#
#   # selftests: zram: zram.sh
#   ...
#   # time: 2.69s
#   ok 1 selftests: zram: zram.sh
#
# This script reads such a log and lists the tests ordered by time,
# status, collection or name, followed by a per-collection summary.


import argparse
import os
import re
import sys

# Result line printed by kselftest/runner.sh, e.g.
#   "not ok 3 selftests: net/mptcp: mptcp_join.sh # TIMEOUT 1800 seconds"
RESULT_RE = re.compile(
    r"^(?P<not_ok>not )?ok \d+ selftests: "
    r"(?P<collection>[^:]+): (?P<test>\S+)"
    r"(?:\s+#\s*(?P<directive>.*))?$"
)
TIME_RE = re.compile(r"^# time: (?P<seconds>\d+\.\d+)s$")

PASS = "ok"
SKIP = "skip"
FAIL = "not ok"

# Order used by --sort status: the interesting results first.
STATUS_ORDER = {FAIL: 0, SKIP: 1, PASS: 2}

STATUS_CHOICES = {"ok": PASS, "skip": SKIP, "fail": FAIL}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Summarise the per-test run time of a kselftest log produced by 'run_kselftest.sh -T'."
    )
    parser.add_argument("log", nargs="?", default="-", help="kselftest output, '-' for stdin (default)")
    parser.add_argument(
        "-s",
        "--sort",
        default="time",
        choices=["time", "status", "collection", "name"],
        help="order of the test list (default: time)",
    )
    parser.add_argument("-r", "--reverse", action="store_true", help="reverse the order of the test list")
    parser.add_argument(
        "--status",
        action="append",
        choices=list(STATUS_CHOICES),
        help="only include tests with this status (may be repeated)",
    )
    parser.add_argument(
        "-c",
        "--collection",
        action="append",
        help="only include this collection and the ones below it, e.g. 'net' (may be repeated)",
    )
    parser.add_argument("-n", "--top", type=int, metavar="N", help="only consider the first N tests")
    parser.add_argument(
        "-f",
        "--fold",
        type=int,
        default=1,
        metavar="N",
        help="fold collections into their first N path "
        "components in the summary, 0 to not fold "
        "(default: 1, so net/mptcp is counted as net)",
    )
    parser.add_argument(
        "--summary-sort",
        default="time",
        choices=["time", "count", "fail", "name"],
        help="order of the summary (default: time)",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--summary-only", action="store_true", help="only print the per-collection summary")
    output.add_argument("--no-summary", action="store_true", help="do not print the per-collection summary")
    return parser.parse_args()


def parse_log(lines):
    """
    Return a dict for every top-level result line in @lines, with the keys:

      collection  e.g. "net/mptcp"
      test        e.g. "mptcp_join.sh"
      name        "<collection>/<test>"
      status      PASS, SKIP or FAIL
      directive   text after '#' on the result line, e.g. "exit=1"
      seconds     run time, or None if there is no time line for the test
    """
    results = []
    seconds = None

    for line in lines:
        line = line.rstrip("\n")

        match = TIME_RE.match(line)
        if match:
            seconds = float(match.group("seconds"))
            continue

        match = RESULT_RE.match(line)
        if not match:
            continue

        directive = match.group("directive") or ""
        if match.group("not_ok"):
            status = FAIL
        elif directive.upper().startswith("SKIP"):
            status = SKIP
        else:
            status = PASS

        collection = match.group("collection")
        test = match.group("test")
        results.append(
            {
                "collection": collection,
                "test": test,
                "name": f"{collection}/{test}",
                "status": status,
                "directive": directive,
                "seconds": seconds,
            }
        )
        # A time line only belongs to the result line that follows it.
        seconds = None

    return results


def run_time(result):
    return result["seconds"] or 0.0


def group_name(result, fold):
    """
    Collection name of @result folded into its first @fold path components,
    e.g. "net/mptcp" becomes "net" for @fold 1. 0 means no folding.
    """
    if fold == 0:
        return result["collection"]
    return "/".join(result["collection"].split("/")[:fold])


def sort_results(results, key):
    if key == "time":
        return sorted(results, key=lambda r: (-run_time(r), r["name"]))
    if key == "status":
        return sorted(results, key=lambda r: (STATUS_ORDER[r["status"]], -run_time(r), r["name"]))
    if key == "collection":
        return sorted(results, key=lambda r: (r["collection"], -run_time(r), r["test"]))
    return sorted(results, key=lambda r: r["name"])


def summarise(name, results):
    summary = {"name": name, "tests": 0, PASS: 0, SKIP: 0, FAIL: 0, "run_time": 0.0}
    for result in results:
        summary["tests"] += 1
        summary[result["status"]] += 1
        summary["run_time"] += run_time(result)

    return summary


def summarise_collections(results, fold):
    collections = {}
    for result in results:
        name = group_name(result, fold)
        collections.setdefault(name, []).append(result)

    return [summarise(name, tests) for name, tests in collections.items()]


def sort_summaries(summaries, key):
    if key == "time":
        return sorted(summaries, key=lambda s: (-s["run_time"], s["name"]))
    if key == "count":
        return sorted(summaries, key=lambda s: (-s["tests"], s["name"]))
    if key == "fail":
        return sorted(summaries, key=lambda s: (-s[FAIL], s["name"]))
    return sorted(summaries, key=lambda s: s["name"])


def format_duration(seconds):
    """
    Format @seconds as e.g. "2.69s", "15m 34s" or "6h 14m 19s", or as "-"
    if @seconds is None.
    """
    if seconds is None:
        return "-"
    if round(seconds, 2) < 60:
        return f"{seconds:.2f}s"

    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours == 0:
        return f"{minutes}m {seconds:02d}s"
    return f"{hours}h {minutes:02d}m {seconds:02d}s"


def print_results(results):
    width = max([len("TEST")] + [len(r["name"]) for r in results])

    print(f"{'TEST':<{width}}  {'TIME':>11}  {'STATUS':<6}  NOTE")
    for r in results:
        print(f"{r['name']:<{width}}  {format_duration(r['seconds']):>11}  {r['status']:<6}  {r['directive']}".rstrip())


def print_summaries(summaries, overall_summary):
    total = {"name": "total"}
    for key in ("tests", PASS, SKIP, FAIL, "run_time"):
        total[key] = sum(s[key] for s in summaries)

    names = ["COLLECTION", total["name"], overall_summary["name"]]
    width = max(len(name) for name in names + [s["name"] for s in summaries])

    def row(s, share):
        return (
            f"{s['name']:<{width}}  {format_duration(s['run_time']):>11}  "
            f"{share:>5}  {s['tests']:>5}  {s[PASS]:>4}  "
            f"{s[SKIP]:>4}  {s[FAIL]:>4}"
        )

    def share(s):
        if not total["run_time"]:
            return "0.0"
        return f"{100 * s['run_time'] / total['run_time']:.1f}"

    print(f"{'COLLECTION':<{width}}  {'TIME':>11}  {'%':>5}  {'TESTS':>5}  {'OK':>4}  {'SKIP':>4}  {'FAIL':>4}")
    for s in summaries:
        print(row(s, share(s)))
    print(row(total, share(total)))
    # The share of the selection is relative to the selection, so it
    # means nothing for the whole log.
    print(row(overall_summary, ""))


def in_collections(result, collections):
    return any(result["collection"] == c or result["collection"].startswith(c + "/") for c in collections)


def main():
    args = parse_args()

    if args.log == "-":
        results = parse_log(sys.stdin)
    else:
        with open(args.log, encoding="utf-8", errors="replace") as log:
            results = parse_log(log)

    if not results:
        sys.exit(f"{args.log}: no kselftest results found")

    overall_summary = summarise("all tests", results)

    filtered_results = results
    if args.status:
        wanted = {STATUS_CHOICES[s] for s in args.status}
        filtered_results = [r for r in filtered_results if r["status"] in wanted]
    if args.collection:
        collections = [c.rstrip("/") for c in args.collection]
        filtered_results = [r for r in filtered_results if in_collections(r, collections)]

    filtered_results = sort_results(filtered_results, args.sort)
    if args.reverse:
        filtered_results.reverse()
    # The summary only covers the tests that are listed.
    filtered_results = filtered_results[: args.top]

    if not args.summary_only:
        print_results(filtered_results)

    if not args.summary_only and not args.no_summary:
        print()

    if not args.no_summary:
        summaries = summarise_collections(filtered_results, args.fold)
        print_summaries(sort_summaries(summaries, args.summary_sort), overall_summary)


if __name__ == "__main__":
    try:
        main()
        sys.stdout.flush()
    except BrokenPipeError:
        # Allow piping into head(1): stop quietly, and keep Python from
        # complaining when it flushes stdout at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
