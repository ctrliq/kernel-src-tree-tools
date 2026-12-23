from dataclasses import dataclass
import logging

import yaml
from git import Repo
from git.exc import GitCommandError
from pathlib3x import Path

# Packaged under kt/data (mirrors kernels.py's data/kernels.yaml) so both an
# editable checkout and an installed package (site-packages/kt/data/) find it;
# pyproject [tool.setuptools.package-data] ships kt/data/*.yaml.
UPSTREAM_SOURCE_FILEPATH = Path(__file__).parent.parent.joinpath("data/upstream_sources.yaml")


def _sha_in_local_repo(repo_dir: Path, sha: str) -> bool:
    """True if sha resolves to a commit object in the local repository."""
    try:
        result = Repo(repo_dir).git.rev_parse("--verify", "--quiet", f"{sha}^{{commit}}")
        return bool(result)
    except GitCommandError:
        return False


def _sha_on_commit_source(repo_dir: Path, commit_source: str, sha: str) -> bool:
    """True if a local remote-tracking ref confirms that commit_source (a remote
    name, or a branch on any remote) contains sha. Never touches the network."""
    try:
        refs = Repo(repo_dir).git.for_each_ref(
            f"--contains={sha}", f"refs/remotes/{commit_source}", f"refs/remotes/*/{commit_source}"
        )
        return bool(refs)
    except GitCommandError:
        return False


def _raise_runtime_error(e: Exception):
    """Translate git/network failures into RuntimeError so callers can report
    an actionable error (ciq-cherry-pick exits with the reason instead of a
    traceback)."""
    raise RuntimeError(f"git operation failed: {e}") from e


@dataclass
class GitRemoteInfo:
    """
    Dataclass that a git remote
    name: name of remote
    url: url from where we can fetch the remote
    """

    name: str
    url: str

    def _add_remote(self, repo_dir: Path = "."):
        """Adds remote in repo_dir"""
        repo = Repo(repo_dir)
        repo.create_remote(name=self.name, url=self.url)

    def effective_url(self, repo_dir: Path = "."):
        """The url fetch() uses: an existing remote's url wins over the configured one."""
        repo = Repo(repo_dir)
        return repo.remotes[self.name].url if self.name in repo.remotes else self.url

    def fetch(self, repo_dir: Path = ".", branch: str = "*"):
        """
        Fetch branch (default: all branches) from the remote into repo_dir. The
        refspec is explicit, so an existing remote limited to other branches
        still gets the requested one.

        Raises:
            RuntimeError: if adding or fetching the remote fails (network,
            auth, bad url), so per-commit error reporting in callers works.
        """
        repo = Repo(repo_dir)
        if self.name not in repo.remotes:
            try:
                self._add_remote(repo_dir=repo_dir)
            except GitCommandError as e:
                _raise_runtime_error(e)

        remote = repo.remotes[self.name]
        if remote.url != self.url:
            # Fetch from the existing url; never silently rewrite remotes the
            # user already configured.
            logging.warning(
                f"remote '{self.name}' exists with url {remote.url}, "
                f"different from configured {self.url}; fetching from the existing url"
            )
        try:
            remote.fetch(f"+refs/heads/{branch}:refs/remotes/{self.name}/{branch}")
        except GitCommandError as e:
            _raise_runtime_error(e)


@dataclass
class UpstreamRemotes:
    remotes: dict[str, GitRemoteInfo]

    @classmethod
    def from_yaml(cls):
        data = None

        with open(UPSTREAM_SOURCE_FILEPATH) as f:
            data = yaml.safe_load(f)

        return cls.from_dict(data=data)

    @classmethod
    def from_dict(cls, data: dict):
        remotes_dict = {}
        for name, url in data.items():
            git_remote_info = GitRemoteInfo(name=name, url=url)
            remotes_dict[name] = git_remote_info

        return cls(remotes=remotes_dict)

    def fetch_remote(self, remote_name: str, repo_dir: Path):
        git_remote_info = self.remotes[remote_name]
        git_remote_info.fetch(repo_dir=repo_dir)

    def fetch_for_commit_source(self, commit_source: str, sha: str, repo_dir: Path):
        """Ensure the objects for commit_source/commit_source_sha are available locally.

        commit_source is a provenance label from a commit header's `commit-source`
        tag and can be either:
          - a remote name configured in upstream_sources.yaml (e.g. "centos-stream-9"),
          - or a branch name (e.g. "linux-6.12.y") carried by one of the configured
            remotes.

        Resolution order:
          1. sha already resolvable locally -> no-op (no network); warn if no
             local remote-tracking ref confirms that commit_source contains it.
          2. commit_source is an upstream_sources.yaml key -> fetch that remote.
          3. commit_source is a branch -> ls-remote the configured remotes (ref
             query only, no objects) and fetch refs/heads/<branch> from each one
             carrying it until sha resolves.
          4. Otherwise raise RuntimeError.

        Raises:
            RuntimeError: if commit_source cannot be resolved to a remote.
        """
        # 1. Fast path: objects are already local.
        if _sha_in_local_repo(repo_dir=repo_dir, sha=sha):
            if not _sha_on_commit_source(repo_dir=repo_dir, commit_source=commit_source, sha=sha):
                logging.warning(
                    f"{sha} is available locally, but no local remote branch confirms it comes from "
                    f"commit-source '{commit_source}'; check the name, it is recorded as given"
                )
            return

        # 2. Remote-name provenance (upstream_sources.yaml key).
        if commit_source in self.remotes:
            self.fetch_remote(remote_name=commit_source, repo_dir=repo_dir)
            return

        # 3. Branch-style provenance: find a configured remote carrying the branch.
        # A remote that cannot be probed or fetched (network down, repo moved)
        # must not abort resolution; log it and try the remaining candidates.
        failures = []
        for git_remote_info in self.remotes.values():
            # Probe what fetch() will actually fetch from.
            url = git_remote_info.effective_url(repo_dir=repo_dir)
            try:
                ls = Repo(repo_dir).git.ls_remote(url, f"refs/heads/{commit_source}")
            except GitCommandError as e:
                logging.warning(f"could not probe remote {git_remote_info.name} ({url}): {e}")
                failures.append(f"{git_remote_info.name}: {e}")
                continue
            if ls.strip():
                logging.info(f"branch {commit_source} found on remote {git_remote_info.name}, fetching")
                try:
                    git_remote_info.fetch(repo_dir=repo_dir, branch=commit_source)
                except RuntimeError as e:
                    logging.warning(f"could not fetch {commit_source} from remote {git_remote_info.name} ({url}): {e}")
                    failures.append(f"{git_remote_info.name}: {e}")
                    continue
                # Remotes can share a branch name (both CentOS streams use "main").
                if _sha_in_local_repo(repo_dir=repo_dir, sha=sha):
                    return
                logging.warning(f"{sha} is not on {git_remote_info.name}/{commit_source}, trying the next remote")

        raise RuntimeError(
            f"commit-source '{commit_source}' is neither an upstream source "
            f"({list(self.remotes.keys())}) nor a branch carrying "
            f"the commit on any of them; and sha {sha} is not available locally. "
            f"Fetch the branch manually and retry." + (f" Failed remotes: {'; '.join(failures)}" if failures else "")
        )
