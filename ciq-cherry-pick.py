import argparse
import copy
import logging
import os
import re
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

import git

from kt.ktlib.ciq_helpers import (
    CIQ_cherry_pick_commit_standardization,
    CIQ_commit_exists_in_current_branch,
    CIQ_find_fixes_in_mainline_current_branch_unapplied,
    CIQ_find_matching_cve,
    CIQ_fixes_references,
    CIQ_get_full_hash,
    CIQ_original_commit_author,
    CIQ_raise_or_warn,
    CIQ_reset_HEAD,
    CIQ_run_git,
    CIQ_setup_vulns_repo,
)
from kt.ktlib.commit_header import CommitHeader
from kt.ktlib.git_remote import UpstreamRemotes
from kt.ktlib.jira import JiraInstance

MERGE_MSG = git.Repo(os.getcwd()).git_dir + "/MERGE_MSG"
MERGE_MSG_BAK = f"{MERGE_MSG}.bak"


class CherryPickException(Exception):
    pass


class CherryPickCommand:
    def __init__(self, args):
        self._vulns_dir = args.vulns_dir
        self._ignore_fixes_check = args.ignore_fixes_check
        self._jira_dry_run = args.jira_dry_run
        jira_url = args.jira_url or os.environ.get("JIRA_URL")
        jira_user = args.jira_user or os.environ.get("JIRA_API_USER")
        jira_key = args.jira_key or os.environ.get("JIRA_API_TOKEN")

        # TODO temporary, this will be different per commit
        self._upstream_ref = args.upstream_ref
        if not all([jira_url, jira_user, jira_key]):
            print("[NOTE]: JIRA credentials not provided. Set via --jira-* args or environment variables.")
            self._jira_instance = None
        else:
            self._jira_instance = JiraInstance(
                server_url=jira_url, api_user=jira_user, api_key=jira_key, project_key="VULN"
            )

        # If cherry picking a CVE, set up the vulns repo as well
        if args.ciq_tag is not None:
            CIQ_setup_vulns_repo(vulns_repo=args.vulns_dir)

        self._pick_fixes = args.pick_fixes

    # Helpers
    def _find_lts_kernel(self, jira_ticket):
        # TODO this won't be necessary when we move to kt
        # Could be multiple tickets separated by ',', use the first one
        ticket = jira_ticket.split(",")[0]
        issue = self._jira_instance.get_issue(issue_key=ticket)
        return issue.get_field("customfield_10381")

    def _adapt_cve_number_with_jira(self, commit_header: CommitHeader) -> CommitHeader:
        if not commit_header.is_cve():
            return commit_header

        # Multiple CVEs (separate cve/cve-bf/cve-pre fields, repeated --ciq-tag
        # entries, or comma-joined in one value) describe dependencies;
        # renumbering via set_cve() would drop that metadata, so leave the
        # tags untouched.  Count individual CVE numbers, not populated fields:
        # '--ciq-tag "cve CVE-A, cve CVE-B"' accumulates into one field.
        cves = commit_header.all_cves()
        if len(cves) > 1:
            print(f"Multiple cve tags {cves}, not adapting the CVE number")
            return commit_header

        origin_cve_number = commit_header.cve_number()

        # Match against the commit actually being picked (the source sha for
        # source-only picks); skip when there is nothing to look up.
        _, pick_sha = commit_header.extract_upstream_name_and_sha()
        if not pick_sha:
            return commit_header

        vuln_cve_number = CIQ_find_matching_cve(vulns_repo=self._vulns_dir, kernel_repo=os.getcwd(), hash_=pick_sha)
        if not vuln_cve_number:
            # Continue with the existing tag
            return commit_header

        commit_header.set_cve(cve_number=vuln_cve_number)
        if not self._jira_instance or not commit_header.jira:
            return commit_header

        # Find the jira ticket corresponding to the CVE if it does not matches the original
        if vuln_cve_number != origin_cve_number:
            kernel = self._find_lts_kernel(jira_ticket=commit_header.jira)
            jira_query = f'''"sRPM[Short text]" ~ "kernel" and "LTS Product[Dropdown]" = "{kernel}" and "CVE ID[Short text]" = "{vuln_cve_number}"'''
            issues, _ = self._jira_instance.search_issues(jql=jira_query)
            if issues:
                new_jira = issues[0].key
                commit_header.jira = new_jira
            else:
                print(
                    f"[WARNING] Could not find ticket for {vuln_cve_number} for {kernel}, using old ticket {commit_header.jira}"
                )

        return commit_header

    def _update_jira_success(self, ticket_key: str):
        if ticket_key is None:
            return

        if self._jira_dry_run:
            print(f"[DRY-RUN] Would assign {ticket_key}")
            print(f"[DRY-RUN] Would transition {ticket_key} to In Progress")
            print(f"[DRY-RUN] Would add a label: automated-patch-applied to {ticket_key}")
            print(
                f"[DRY-RUN] Would add worklog: 30m time spent with comment 'CVE automation: Applied upstream patch' to {ticket_key}"
            )

            return

        if self._jira_instance is None:
            return

        self._jira_instance.assign_ticket(issue_key=ticket_key)
        self._jira_instance.transition_issue(issue_key=ticket_key, transition_name="In Progress")
        self._jira_instance.update_labels(issue_key=ticket_key, labels=["automated-patch-applied"])
        self._jira_instance.add_worklog(
            issue_key=ticket_key,
            time_spent="30m",
            comment="CVE automation: Applied upstream patch",
            started=datetime.now(),
        )

    def _update_jira_failure(self, ticket_key: str):
        if ticket_key is None:
            return

        if self._jira_dry_run:
            print(f"[DRY-RUN] Would add a label: automated-patch-failed to {ticket_key}")
            return

        if self._jira_instance is None:
            return

        self._jira_instance.update_labels(issue_key=ticket_key, labels=["automated-patch-failed"])

    def _check_fixes(self, sha):
        """
        Checks if commit has "Fixes:" references and if so, it checks if the
        commit(s) that it tries to fix are part of the current branch
        """

        fixes = CIQ_fixes_references(repo_path=os.getcwd(), sha=sha)
        if len(fixes) == 0:
            logging.warning("The commit you try to cherry pick has no Fixes: reference; review it carefully")
            return

        not_present_fixes = []
        for fix in fixes:
            if not CIQ_commit_exists_in_current_branch(os.getcwd(), fix):
                not_present_fixes.append(fix)

        err = f"The commit you want to cherry pick has the following Fixes: references that are not part of the tree {not_present_fixes}"
        CIQ_raise_or_warn(cond=not_present_fixes, error_msg=err, warn=self._ignore_fixes_check)

    def _manage_commit_message(self, commit_header: CommitHeader, commit_successful: bool):
        """
        Standardize the commit message by including the ciq_tags, original
        author and the original commit full sha.

        Original message location: MERGE_MSG
        Makes a copy of the original message in MERGE_MSG_BAK

        The new standardized commit message is written to MERGE_MSG
        """

        subprocess.run(["cp", MERGE_MSG, MERGE_MSG_BAK], check=True)

        try:
            with open(MERGE_MSG, "r") as file:
                original_msg = file.readlines()
        except IOError as e:
            raise RuntimeError(f"Failed to read commit message from {MERGE_MSG}: {e}") from e

        # git appends a "# Conflicts:" comment block to MERGE_MSG on a conflicted
        # cherry-pick, and committing with -F doesn't strip comment lines. Drop the
        # block to keep it out of the final commit message.
        for i, line in enumerate(original_msg):
            if line.rstrip("\n") == "# Conflicts:":
                original_msg = original_msg[:i]
                break

        if not commit_successful:
            commit_header.upstream_diff = "|"

        new_msg = CIQ_cherry_pick_commit_standardization(lines=original_msg, commit_header=commit_header)

        print(f"\n Original Message located here: {MERGE_MSG_BAK}")

        try:
            with open(MERGE_MSG, "w") as file:
                file.writelines(new_msg)
        except IOError as e:
            raise RuntimeError(f"Failed to write commit message to {MERGE_MSG}: {e}") from e

    def full_cherry_pick(self, commit_header: CommitHeader):
        """
        Cherry picks a commit from upstream-ref along with its Fixes: references.
        If cherry-pick or cherry_pick_fixes fail, the exception is propagated
        If one of the cherry picks fails, an exception is raised and the previous
        successful cherry picks are left as they are.
        """

        updated_commit_header = self._adapt_cve_number_with_jira(commit_header=commit_header)

        # Cherry pick the commit
        try:
            self._cherry_pick(commit_header=updated_commit_header)
        except (CherryPickException, RuntimeError) as e:
            self._update_jira_failure(ticket_key=updated_commit_header.jira)
            raise e

        # Cherry pick the fixed-by dependencies (on by default; opt out with --no-pick-fixes)
        if self._pick_fixes:
            try:
                self._cherry_pick_fixes(original_commit_header=updated_commit_header)
            except (CherryPickException, RuntimeError) as e:
                # TODO would add some extra information to jira if the cve-bf deps are not applied
                raise e

        # Update jira only if its deps are applied as well
        self._update_jira_success(ticket_key=updated_commit_header.jira)

    def _cherry_pick(self, commit_header: CommitHeader):
        """
        Cherry picks a commit and it adds the ciq standardized format
        In case of error (cherry pick conflict):
            - MERGE_MSG.bak contains the original commit message
            - MERGE_MSG contains the standardized commit message
            - Conflict has to be solved manually
        In case of runtime errors that are not cherry pick conflicts, the cherry
        pick changes are reverted. (git reset --hard HEAD)

        In case of success:
            - the commit is cherry picked
            - MERGE_MSG.bak keeps the original message
            - MERGE_MSG holds the standardized message that gets committed
        """

        _, upstream_hash = commit_header.extract_upstream_name_and_sha()
        self._check_fixes(sha=upstream_hash)

        # Commit message is in MERGE_MSG
        commit_successful = True
        try:
            print(f"Cherry Pick New Message for {upstream_hash}")
            CIQ_run_git(repo_path=os.getcwd(), args=["cherry-pick", "-nsx", upstream_hash])
        except RuntimeError:
            commit_successful = False

        author = CIQ_original_commit_author(repo_path=os.getcwd(), sha=upstream_hash)
        if author is None:
            raise RuntimeError(f"Could not find author of commit {upstream_hash}")
        commit_header.commit_author = author

        try:
            self._manage_commit_message(commit_header=commit_header, commit_successful=commit_successful)
        except RuntimeError as e:
            CIQ_reset_HEAD(repo=os.getcwd())
            raise RuntimeError(f"Could not create proper commit message: {e}") from e

        if not commit_successful:
            error_str = (
                f"[FAILED] git cherry-pick -nsx {upstream_hash}\n"
                "Manually resolve conflict and add explanation under `upstream-diff` tag in commit message\n"
            )
            raise CherryPickException(error_str)

        CIQ_run_git(repo_path=os.getcwd(), args=["commit", "-F", MERGE_MSG])

    def _cherry_pick_fixes(self, original_commit_header: CommitHeader):
        """
        Check upstream_ref for commits that have this reference:
        Fixes: <sha>. If any, these will also be cherry picked with the ciq
        tag = cve-bf. If the tag was cve-pre, it stays the same.
        """
        # Fixes: follow-ups are searched in mainline. Without a mainline sha
        # (source-only pick, e.g. from centos-stream-9 or lore) there is
        # nothing to search for.
        mainline_sha = original_commit_header.commit
        if not mainline_sha or mainline_sha == "-":
            print("[NOTE]: No mainline commit for this pick, skipping Fixes: check")
            return

        fixes_in_mainline = CIQ_find_fixes_in_mainline_current_branch_unapplied(
            repo=os.getcwd(),
            upstream_ref=self._upstream_ref,
            hash_=mainline_sha,  # TODO this original_commit_header stuff
        )
        # TODO print all fixes I think
        for full_hash, display_str in fixes_in_mainline:
            print(f"Extra cherry picking {full_hash}: {display_str}")
            bf_commit_header = copy.deepcopy(original_commit_header)
            bf_commit_header.make_it_cve_bf()
            # Follow-ups are mainline commits; clear the source provenance so
            # extract_upstream_name_and_sha() uses the follow-up sha instead of
            # re-picking the original source commit.
            bf_commit_header.commit = full_hash
            bf_commit_header.commit_source = None
            bf_commit_header.commit_source_sha = None
            bf_commit_header.commit_source_author = None
            self.full_cherry_pick(commit_header=bf_commit_header)


def resolve_sha_alias(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Fold the deprecated --sha flag into --commit.

    Both name the same internal parameter. Passing both with conflicting
    values is an error; otherwise --sha (when given) wins over an unset
    --commit. Must be called right after parse_args(), before anything
    reads args.commit.
    """
    sha = getattr(args, "sha", None)
    if sha is None:
        return

    if args.commit and args.commit != sha:
        parser.error("--commit and --sha are aliases; specify only one of them")

    args.commit = sha
    args.sha = None


def resolve_ticket_alias(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Fold the deprecated --ticket flag into --jira.

    Same pattern as resolve_sha_alias: --ticket names the same parameter as
    --jira. Passing both with conflicting values is an error.
    """
    ticket = getattr(args, "ticket", None)
    if ticket is None:
        return

    if args.jira and args.jira != ticket:
        parser.error("--jira and --ticket are aliases; specify only one of them")

    args.jira = ticket
    args.ticket = None


FULL_COMMIT_SHA_RE = re.compile(r"[0-9a-fA-F]{40}")


def from_argsparse_to_commit_header(args: argparse.Namespace) -> CommitHeader:
    if args.commit and args.commit != "-":
        if FULL_COMMIT_SHA_RE.fullmatch(args.commit):
            # A full mainline sha is provenance: it is recorded in the commit
            # message even when --commit-source-sha selects the object to pick.
            # Keep it verbatim so a checkout holding the source backport but
            # not its mainline counterpart can still pick from the source.
            pass
        else:
            try:
                args.commit = CIQ_get_full_hash(repo=os.getcwd(), short_hash=args.commit)
            except RuntimeError as e:
                if args.commit_source_sha:
                    raise RuntimeError(
                        f"--commit {args.commit} cannot be expanded locally: {e}\n"
                        "For an alternate-source pick pass the full 40-char mainline sha; "
                        "it is stored as provenance without fetching the mainline object."
                    ) from e
                raise

    if args.commit_source_sha:
        if args.commit_source:
            upstream_remotes = UpstreamRemotes.from_yaml()
            upstream_remotes.fetch_for_commit_source(
                commit_source=args.commit_source, sha=args.commit_source_sha, repo_dir=Path(os.getcwd())
            )
        args.commit_source_sha = CIQ_get_full_hash(repo=os.getcwd(), short_hash=args.commit_source_sha)

    # Only the header fields the CLI provides. Passing vars(args) wholesale would
    # route flags like --jira-key into CommitHeader.extras and leak them into the
    # commit message.
    header_fields = {
        "jira": args.jira,
        "commit": args.commit,
        "commit_source": args.commit_source,
        "commit_source_sha": args.commit_source_sha,
    }

    if args.ciq_tag is not None:
        # TODO make it smarter maybe idk
        for tag in args.ciq_tag.split(","):
            parts = tag.strip().split(" ", 1)
            if len(parts) != 2:
                raise ValueError(f"Invalid --ciq-tag '{tag}', expected '<name> <value>'")
            name, value = parts
            # Tag names are hyphenated (cve-pre, cve-bf, ...); CommitHeader
            # fields are underscored.
            key = name.replace("-", "_")
            if key in header_fields and header_fields[key]:
                # Repeated jira/cve-family tags accumulate instead of
                # overwriting, so "cve CVE-1, cve CVE-2" keeps both values.
                header_fields[key] = f"{header_fields[key]}, {value}"
            else:
                header_fields[key] = value

    return CommitHeader.from_dict(header_fields)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument(
        "--commit",
        dest="commit",
        required=False,
        help="Target SHA1 to cherry-pick",
    )  # TODO check if commit exists or not
    parser.add_argument(
        "--sha",
        dest="sha",
        required=False,
        help="Deprecated alias for --commit (kept for existing callers, e.g. kernel-tools cve_remediation_automation)",
    )
    parser.add_argument(
        "--jira", dest="jira", help="Ticket associated to cherry-pick work, comma separated list is supported."
    )
    parser.add_argument(
        "--ticket",
        dest="ticket",
        required=False,
        help="Deprecated alias for --jira (kept for existing callers, e.g. kernel-tools cve_remediation_automation)",
    )
    parser.add_argument(
        "--ciq-tag",
        help="Tags for commit message <feature><-optional modifier> <identifier>.\n"
        "example: cve CVE-2022-45884 - A patch for a CVE Fix.\n"
        "         cve-bf CVE-1974-0001 - A bug fix for a CVE currently being patched\n"
        "         cve-pre CVE-1974-0001 - A pre-condition or dependency needed for the CVE\n"
        "Multiple tags are separated with a comma. ex: cve CVE-1974-0001, cve CVE-1974-0002\n",
    )
    parser.add_argument(
        "--upstream-ref",
        default="origin/kernel-mainline",
        help="Reference to upstream mainline branch (default: origin/kernel-mainline)",
    )
    # TODO upstream ref, what is this??
    parser.add_argument(
        "--commit-source",
        help="Reference to upstream remote name if mainline is not the source",
    )
    parser.add_argument(
        "--commit-source-sha", help="Actual commit sha of the commit is fetched from other sources than mainline"
    )

    parser.add_argument(
        "--ignore-fixes-check",
        action="store_true",
        help="Continue even if the commit(s) referenced in Fixes: tags are not present in the current branch",
    )
    parser.add_argument(
        "--pick-fixes",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Also cherry pick mainline commits whose Fixes: references this commit, tagged cve-bf "
        "(default: on; use --no-pick-fixes to disable)",
    )

    parser.add_argument(
        "--jira-url",
        required=False,
        help="JIRA server URL.",
    )
    parser.add_argument(
        "--jira-user",
        required=False,
        help="JIRA user email",
    )
    parser.add_argument(
        "--jira-key",
        required=False,
        help="JIRA API Key",
    )
    parser.add_argument(
        "--jira-dry-run",
        help="Do not make any changes to JIRA, just print what would be done",
        action="store_true",
        default=False,
    )
    parser.add_argument(
        "--vulns-dir", default="../vulns", help="Path to the kernel vulnerabilities repo (default: ../vulns)"
    )
    return parser


if __name__ == "__main__":
    print("CIQ custom cherry picker")

    logging.basicConfig(level=logging.INFO)

    parser = build_parser()
    args = parser.parse_args()

    resolve_sha_alias(args=args, parser=parser)
    resolve_ticket_alias(args=args, parser=parser)

    # Let construction errors propagate: swallowing them here would crash
    # later on an uninitialized cherry_pick_command anyway.
    cherry_pick_command = CherryPickCommand(args=args)

    commit_header = from_argsparse_to_commit_header(args)
    if commit_header.extract_upstream_name_and_sha() == (None, None):
        parser.error("nothing to cherry-pick: provide --commit/--sha, or --commit-source-sha")
    print(f"Commit header:\n{commit_header.to_str()}")

    try:
        cherry_pick_command.full_cherry_pick(commit_header=commit_header)
    except CherryPickException as e:
        logging.error(e)
        sys.exit(1)
    except Exception as e:
        logging.error(f"full_cherry_pick failed {e}")
        traceback.print_exc()
        sys.exit(1)
