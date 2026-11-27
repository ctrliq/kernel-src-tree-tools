from pathlib3x import Path

from kt.commands.content_release.impl import ContentRelease


def test_creates_missing_dir(tmp_path):
    ws = Path(tmp_path)
    d = ContentRelease._fresh_build_files_dir(ws)
    assert d == ws / "build_files"
    assert d.is_dir() and not any(d.iterdir())
    assert not (ws / "build_files.prev").exists()


def test_keeps_empty_dir(tmp_path):
    ws = Path(tmp_path)
    (ws / "build_files").mkdir()
    ContentRelease._fresh_build_files_dir(ws)
    assert not (ws / "build_files.prev").exists()


def test_moves_previous_build(tmp_path):
    ws = Path(tmp_path)
    (ws / "build_files").mkdir()
    (ws / "build_files" / "kernel-1.src.rpm").write_text("old")

    d = ContentRelease._fresh_build_files_dir(ws)

    assert not any(d.iterdir())
    assert (ws / "build_files.prev" / "kernel-1.src.rpm").read_text() == "old"


def test_replaces_older_prev(tmp_path):
    ws = Path(tmp_path)
    (ws / "build_files.prev").mkdir()
    (ws / "build_files.prev" / "kernel-0.src.rpm").write_text("oldest")
    (ws / "build_files").mkdir()
    (ws / "build_files" / "kernel-1.src.rpm").write_text("old")

    ContentRelease._fresh_build_files_dir(ws)

    assert [p.name for p in (ws / "build_files.prev").iterdir()] == ["kernel-1.src.rpm"]
