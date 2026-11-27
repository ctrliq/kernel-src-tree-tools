import pytest
from git import Repo

from kt.commands.content_release.impl import ContentRelease


@pytest.fixture
def src_repo(tmp_path):
    repo = Repo.init(tmp_path)
    with repo.config_writer() as cw:
        cw.set_value("user", "name", "Test")
        cw.set_value("user", "email", "test@example.com")
    (tmp_path / "file").write_text("1\n")
    repo.index.add(["file"])
    repo.index.commit("first")
    return repo


def _commit(repo, content):
    f = repo.working_tree_dir + "/file"
    with open(f, "w") as fh:
        fh.write(content)
    repo.index.add(["file"])
    repo.index.commit(content)


def test_no_tags(src_repo):
    ContentRelease._check_not_already_released(src_repo.working_tree_dir)


def test_release_tag_on_older_commit(src_repo):
    src_repo.create_tag("ciq_kernel-5.14.0-284.30.1+46.1.el9_2_ciq")
    _commit(src_repo, "2\n")
    ContentRelease._check_not_already_released(src_repo.working_tree_dir)


def test_unrelated_tag_on_head(src_repo):
    src_repo.create_tag("my-test-tag")
    ContentRelease._check_not_already_released(src_repo.working_tree_dir)


@pytest.mark.parametrize(
    "tag",
    ["ciq_kernel-5.14.0-284.30.1+47.1.el9_2_ciq", "fips_kernel-4.18.0-425.13.1.el8_7.35.1"],
)
def test_release_tag_on_head(src_repo, tag):
    src_repo.create_tag(tag)
    with pytest.raises(RuntimeError, match="already tagged") as e:
        ContentRelease._check_not_already_released(src_repo.working_tree_dir)
    assert f"tag -d {tag}" in str(e.value)
