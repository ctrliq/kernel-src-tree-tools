from __future__ import annotations

import inspect
import re
from dataclasses import asdict, dataclass
from typing import Optional

from kt.ktlib.ciq_tag import CiqMsg

CVE_NUMBER_RE = r"(?i)cve-\d{4}-\d+"
# Leading hex token of a 'commit' tag value: 12-40 hex chars ending at a word
# boundary (the pre-CommitHeader checkers accepted 12..40).  Trailing prose
# ('commit <sha> upstream.' of stable-style commits) and URL values are not
# shas a checker can look up.
UPSTREAM_SHA_RE = re.compile(r"[0-9a-fA-F]{12,40}\b")


def _normalize_cve_value(value: str) -> str:
    """Upper-case CVE ids; leave any other value (prose, lists) untouched."""
    value = value.strip()
    return value.upper() if re.fullmatch(CVE_NUMBER_RE, value) else value


@dataclass
class CommitHeader:
    """
    Name-field view of the CIQ tag block in a commit message.
    At the moment it represents only commits for cve fixes.
    """

    jira: Optional[str] = None
    # TODO maybe have a union of these cve_bf, cve_pre and cve) idk
    cve: Optional[str] = None
    cve_bf: Optional[str] = None
    cve_pre: Optional[str] = None
    commit_author: Optional[str] = None
    commit: Optional[str] = None
    commit_source: Optional[str] = None
    commit_source_sha: Optional[str] = None
    commit_source_author: Optional[str] = None
    upstream_diff: Optional[str] = None

    # There are a pile of other tags that have not been codified consistently keep them rather than silently
    # dropping them.  Provides the option of using them in the future if needed.
    extras: Optional[dict] = None

    def __post_init__(self):
        # Every value of every tag as parsed: not a dataclass field.  Ignored by asdict()/to_str().
        # populated by from_ciq_msg()
        self._raw_tags: dict = {}

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        # A field assigned after parsing must win over the parsed occurrences:
        # _raw_tags feeds to_str()/jiras()/all_cves()/upstream_commits() and
        # would keep reporting the values that were just replaced.
        # __init__ runs before __post_init__ creates _raw_tags, so CLI-built
        # headers (empty _raw_tags) are unaffected.
        raw = self.__dict__.get("_raw_tags")
        if raw and name in raw:
            del raw[name]

    @classmethod
    def from_dict(cls, env):
        params = inspect.signature(cls).parameters
        known = {k: v for k, v in env.items() if k in params and k != "extras"}
        # CVE numbers are matched case-insensitively upstream and always stored
        # upper-cased (CVE-\d{4}-\d+); tag values with extra prose are kept as-is.
        for key in ("cve", "cve_bf", "cve_pre"):
            value = known.get(key)
            if value and re.fullmatch(CVE_NUMBER_RE, value.strip()):
                known[key] = value.strip().upper()
        extras = {k: v for k, v in env.items() if k not in params and v is not None}
        header = cls(**known)
        if extras:
            header.extras = extras
        return header

    @classmethod
    def from_ciq_msg(cls, ciq_msg: CiqMsg) -> CommitHeader:
        # CiqMsg has multible values for tags and their values. The scalar
        # fields keep the first value; every occurrence is collected in
        # _raw_tags so callers (jiras(), upstream_commits()) can see them all.
        msg_dict = {}
        raw: dict = {}
        for tag, value in ciq_msg._tags_dict.items():
            # TODO a bug here around upstream-diff from CiqMsg, this is an workaround
            if type(tag.value) is tuple:
                name = tag.value[0][0]
            else:
                name = tag.value[0]

            tag_name = name.replace("-", "_")
            for v in value:  # Collect all tags.
                # 'Commit <sha> ("subject") introduced ...' is upstream prose that
                # the case-insensitive keyword match picks up at the start of an
                # untagged body; only a lowercase 'commit' keyword is a CIQ commit
                # tag (the pre-CommitHeader checkers matched '^commit'
                # case-sensitively).
                if tag_name == "commit" and v[1]._keyword != "commit":
                    continue
                raw.setdefault(tag_name, []).append(v[1]._value)
            if tag_name not in raw:
                continue
            msg_dict[tag_name] = raw[tag_name][0]  # use the first value for the tag

        header = cls.from_dict(msg_dict)
        header._raw_tags = raw

        return header

    @classmethod
    def from_commit_body(cls, commit_body: str) -> CommitHeader:
        # A multiline tag value (upstream-diff, Empty-Commit) that runs to the
        # end of the message needs a trailing blank line for the multiline
        # boundary seeker (\n\s*\n) to terminate it; git only guarantees one
        # final "\n".  Normalize instead of raising: jira_pr_check.py and
        # run_interdiff.py call this on arbitrary PR commits and one odd
        # message must not abort their whole report.
        if commit_body and not commit_body.endswith("\n\n"):
            commit_body += "\n" if commit_body.endswith("\n") else "\n\n"
        ciq_msg = CiqMsg(commit_body)
        return cls.from_ciq_msg(ciq_msg=ciq_msg)

    def to_str(self) -> str:
        lines = []
        # Single-line extras must be written before any multiline tag value
        # (upstream-diff): a multiline tag runs to the next blank line, so
        # anything written after it is parsed back as part of its value.
        extra_lines = [f"{k.replace('_', '-')} {v}" for k, v in (self.extras or {}).items()]
        for key, value in asdict(self).items():
            if key == "extras":
                continue
            if key == "upstream_diff" and extra_lines:
                lines += extra_lines
                extra_lines = []
            if not value:
                continue
            # Headers parsed from a commit body can repeat a tag (multiple
            # jira/cve/commit lines); serialize every occurrence as its own
            # line.  Comma-joined scalar values (from --ciq-tag accumulation)
            # are split into one line each as well.
            values = self._raw_tags.get(key) if self._raw_tags else None
            if not values:
                values = [value]
            for v in values:
                if not v:
                    continue
                if key in ("jira", "cve", "cve_bf", "cve_pre") and "," in v:
                    lines += [f"{key.replace('_', '-')} {t.strip()}" for t in v.split(",") if t.strip()]
                else:
                    lines.append(f"{key.replace('_', '-')} {v}")
        lines += extra_lines

        return "\n".join(lines)

    def jiras(self) -> list:
        # Return a list of individual jira tickets. Handles both repeated
        # `jira <ticket>` lines and comma- or whitespace-separated values on
        # one line; splitting on commas alone leaves 'VULN-1 VULN-2' as one
        # bogus ticket that still passes the VULN- filter.
        tickets = []
        for value in self._raw_tags.get("jira", [self.jira]):
            if not value:
                continue
            tickets += [t.strip() for t in re.split(r"[,\s]+", value) if t.strip()]
        return tickets

    def upstream_commits(self) -> list:
        # Upstream references from the commit tag: the leading hex token only,
        # lowercased.  Tag values can carry trailing prose ('<sha> upstream.'
        # in stable-style commits) or be URLs; neither is a sha a checker can
        # look up.
        values = self._raw_tags.get("commit", [self.commit]) if self._raw_tags else [self.commit]
        shas = []
        for value in values or []:
            if not value or value.strip() == "-":
                continue
            m = UPSTREAM_SHA_RE.match(value.strip())
            if m:
                shas.append(m.group(0).lower())
        return shas

    def is_cve(self) -> bool:
        return self.cve or self.cve_bf or self.cve_pre

    # A commit header may have multiple cve tags. But we are interested if it has the cve tag, since that
    # is the commit it represents
    # If not cve tag, check cve-bf or cve-pre
    # we may have situations where a commit has (cve, cve-pre) or (cve, cve-bf) because a deps may be a cve itself, because we do not enforce this, but our current tooling uses only tag
    def cve_number(self) -> str:
        if self.cve:
            return self.cve

        if self.cve_bf:
            return self.cve_bf

        if self.cve_pre:
            return self.cve_pre

    def set_cve(self, cve_number):
        # Make sure only one cve tag is used
        # Our current tooling uses only 1 tag at the moment, but this may change and result in a commit that has 2 cve tags (cve, cve-bf) or (cve, cve-pre) for commits that are deps but cve as well
        original_tags = ", ".join(
            f"{t} {v}" for t, v in (("cve", self.cve), ("cve-bf", self.cve_bf), ("cve-pre", self.cve_pre)) if v
        )
        # The scalar assignments drop the parsed occurrences themselves
        # (see __setattr__).
        self.cve_bf = None
        self.cve_pre = None
        self.cve = cve_number
        # Re-record the new value so all_cves()/to_str() report it.
        if self._raw_tags:
            self._raw_tags["cve"] = [cve_number]
        print(f"CVE {cve_number} for hash {self.commit} and original tags {original_tags}")

    def make_it_cve_bf(self):
        # Interchange cve with cve-bf
        if not self.is_cve():
            return

        # It already has a cve_bf val, it's fine
        if self.cve_bf:
            return

        # Move every parsed cve occurrence BEFORE assigning the scalars:
        # __setattr__ drops the parsed values of a field as soon as it is
        # assigned.
        moved = self._raw_tags.pop("cve", []) if self._raw_tags else []
        self.cve_bf = self.cve
        self.cve = None
        if moved:
            self._raw_tags["cve_bf"] = moved

    def primary_cves(self) -> list:
        """CVE numbers from the `cve` tag only (not cve-bf / cve-pre); comma or
        whitespace lists split.

        check_kernel_commits.py compares the commit against upstream CVE
        associations; the pre-CommitHeader checker matched only the 'cve' tag
        ('(?<!\\S)cve\\s+(CVE-...)'), never cve-bf/cve-pre.  Including those
        would turn the CVE-MISSING warning for cve-bf commits into a
        CVE-MISMATCH error."""
        values = (
            self._raw_tags.get("cve", [self.cve] if self.cve else [])
            if self._raw_tags
            else ([self.cve] if self.cve else [])
        )
        return [_normalize_cve_value(c) for v in values or [] for c in re.split(r"[,\s]+", v) if c.strip()]

    def all_cves(self) -> list:
        """Return a list of cve numbers.

        A tag value may list several CVEs comma-separated (cve CVE-1, CVE-2);
        split those into individual numbers.  A header parsed from a commit
        body may also repeat the tags; every occurrence is collected (see
        _raw_tags), not just the first value like the scalar fields hold.
        """

        if self._raw_tags:
            groups = (
                self._raw_tags.get("cve", [self.cve] if self.cve else []),
                self._raw_tags.get("cve_bf", [self.cve_bf] if self.cve_bf else []),
                self._raw_tags.get("cve_pre", [self.cve_pre] if self.cve_pre else []),
            )
        else:
            # Header built from scalars (argparse, from_dict): fall back.
            groups = (
                [self.cve] if self.cve else [],
                [self.cve_bf] if self.cve_bf else [],
                [self.cve_pre] if self.cve_pre else [],
            )

        cves = []
        for values in groups:
            for value in values:
                cves += [_normalize_cve_value(c) for c in re.split(r"[,\s]+", value) if c.strip()]

        return cves

    def extract_upstream_name_and_sha(self):
        """Return a pair of (commit_source, commit_source_sha) if source is not mainline
        Otherwise returns (None, commit) if the source is mainline
        """

        if self.commit_source_sha:
            return (self.commit_source, self.commit_source_sha)

        commits = self.upstream_commits()
        if commits:
            return (None, commits[0])

        return (None, None)
