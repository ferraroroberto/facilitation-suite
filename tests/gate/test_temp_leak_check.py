"""The gate's temp-leak stage names what a test run left in its temp folder, and the scratch helper leaves none."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from scripts.gates import temp_leak_check
from tests.fixtures.scratch import remove_tree, scratch_dir


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The folder under test; `tmp_path` itself already holds the autouse fixture's `env`."""
    folder = tmp_path / "root"
    folder.mkdir()
    return folder


def test_an_empty_folder_is_clean(root: Path) -> None:
    assert temp_leak_check.main(["x", str(root)]) == temp_leak_check.EXIT_CLEAN


def test_a_left_folder_and_a_left_file_fail_and_are_named(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / "tmpabc123").mkdir()
    (root / "stray.txt").write_text("x", encoding="utf-8")
    assert temp_leak_check.main(["x", str(root)]) == temp_leak_check.EXIT_LEFTOVERS
    out = capsys.readouterr().out
    assert "tmpabc123" in out and "stray.txt" in out


def test_a_tools_own_cache_is_not_a_leak(root: Path) -> None:
    (root / "pytest-of-someone").mkdir()
    (root / "node-compile-cache").mkdir()
    assert temp_leak_check.leftovers(root) == []


def test_a_missing_folder_is_not_confirmed_never_clean(tmp_path: Path) -> None:
    assert temp_leak_check.main(["x", str(tmp_path / "gone")]) == temp_leak_check.EXIT_NOT_CONFIRMED
    assert temp_leak_check.main(["x"]) == temp_leak_check.EXIT_NOT_CONFIRMED


def test_scratch_dir_removes_a_tree_with_a_read_only_file(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setenv("TMP", str(root))
    monkeypatch.setenv("TEMP", str(root))
    monkeypatch.setattr("tempfile.tempdir", None)  # re-read the two variables above
    with scratch_dir("fs-scratch-test-") as made:
        locked = made / "sub" / "locked.txt"
        locked.parent.mkdir()
        locked.write_text("x", encoding="utf-8")
        os.chmod(locked, stat.S_IREAD)
    assert not made.exists()
    assert temp_leak_check.leftovers(root) == []


def test_remove_tree_raises_when_the_folder_cannot_go(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A cleanup that fails is reported, not swallowed: the next gate run's leak check would have named a ghost."""
    def refuse(*_: object, **__: object) -> None:
        raise PermissionError("held by another process")

    monkeypatch.setattr("shutil.rmtree", refuse)
    with pytest.raises(PermissionError):
        remove_tree(tmp_path, wait_s=0.3)
