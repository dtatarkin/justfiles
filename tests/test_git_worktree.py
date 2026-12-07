import os
import subprocess
import sys
from pathlib import Path

import pytest

MODULE = Path(__file__).parents[1] / "git.just"
JUST = Path(sys.executable).parent / "just"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def just(cwd: Path, *args: str, lanes: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a recipe with `WORKTREE_LANES` set to `lanes`, or unset whatever the caller's is."""
    env = {k: v for k, v in os.environ.items() if k != "WORKTREE_LANES"}
    if lanes is not None:
        env["WORKTREE_LANES"] = lanes
    return subprocess.run(
        [str(JUST), "--justfile", str(MODULE), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def remote_head(main: Path, remote: str, branch: str) -> None:
    """Record what a clone from `remote` would: its branch and its HEAD naming it."""
    git(main, "update-ref", f"refs/remotes/{remote}/{branch}", branch)
    git(main, "symbolic-ref", f"refs/remotes/{remote}/HEAD", f"refs/remotes/{remote}/{branch}")


@pytest.fixture
def main(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "init")
    git(path, "branch", "other")
    return path


def lane(main: Path, name: str = "lane", lanes: str | None = None) -> Path:
    added = just(main, "worktree-add", name, "main", "-b", name, lanes=lanes)
    assert added.returncode == 0, added.stderr
    lane_dir = main / ".lanes" if lanes == "inside" else main.parent / "repo.lanes"
    worktree = lane_dir / name
    git(worktree, "commit", "-q", "--allow-empty", "-m", "work")
    return worktree


def landed(main: Path, worktree: Path) -> bool:
    return git(main, "log", "-1", "--format=%s", "main") == "work" and not worktree.exists()


class TestWorktreeAdd:
    def test_puts_the_lane_beside_the_checkout_by_default(self, main: Path) -> None:
        worktree = lane(main)
        assert worktree.is_dir()
        assert not (main / ".lanes").exists()

    def test_puts_the_lane_beside_the_checkout_when_asked_to(self, main: Path) -> None:
        worktree = lane(main, lanes="beside")
        assert worktree.is_dir()
        assert not (main / ".lanes").exists()

    def test_puts_the_lane_inside_the_checkout_when_asked_to(self, main: Path) -> None:
        worktree = lane(main, lanes="inside")
        assert worktree.is_dir()
        assert (main / ".lanes" / ".gitignore").read_text() == "*\n"
        assert not (main.parent / "repo.lanes").exists()
        assert git(main, "status", "--porcelain", "--ignored=no") == ""

    def test_a_second_lane_inside_keeps_the_ignore_file(self, main: Path) -> None:
        lane(main, lanes="inside")
        (main / ".lanes" / ".gitignore").write_text("*\n# kept\n")
        lane(main, "second", lanes="inside")
        assert (main / ".lanes" / ".gitignore").read_text() == "*\n# kept\n"

    def test_refuses_any_other_placement(self, main: Path) -> None:
        result = just(main, "worktree-add", "lane", "main", "-b", "lane", lanes="elsewhere")
        assert result.returncode == 1
        assert "WORKTREE_LANES is 'elsewhere'" in result.stderr
        assert not (main / ".lanes").exists()
        assert not (main.parent / "repo.lanes").exists()
        assert git(main, "branch", "--list", "lane") == ""

    def test_a_failed_first_lane_inside_leaves_no_lane_directory(self, main: Path) -> None:
        result = just(main, "worktree-add", "lane", "no-such-commit", lanes="inside")
        assert result.returncode == 1
        assert not (main / ".lanes").exists()


class TestWorktreeLand:
    def test_lands_on_the_one_branch_the_remotes_name(self, main: Path) -> None:
        remote_head(main, "origin", "main")
        worktree = lane(main)
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)

    def test_lands_on_the_checkout_branch_without_a_remote_head(self, main: Path) -> None:
        worktree = lane(main)
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)

    def test_disagreeing_remotes_defer_to_the_checkout_branch(self, main: Path) -> None:
        remote_head(main, "aws", "other")
        remote_head(main, "bitbucket", "main")
        worktree = lane(main)
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)

    def test_disagreeing_remotes_refuse_a_checkout_on_neither(self, main: Path) -> None:
        remote_head(main, "aws", "other")
        remote_head(main, "bitbucket", "main")
        worktree = lane(main)
        git(main, "switch", "-q", "-c", "elsewhere")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 1
        assert "remotes disagree" in result.stderr
        assert "aws/HEAD -> other" in result.stderr
        assert "bitbucket/HEAD -> main" in result.stderr
        assert worktree.exists()

    def test_a_single_remote_head_still_refuses_another_branch(self, main: Path) -> None:
        remote_head(main, "origin", "main")
        worktree = lane(main)
        git(main, "switch", "-q", "other")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 1
        assert "on main" in result.stderr
        assert worktree.exists()

    def test_the_last_lane_inside_takes_the_lane_directory_with_it(self, main: Path) -> None:
        worktree = lane(main, lanes="inside")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)
        assert not (main / ".lanes").exists()

    def test_a_lane_inside_leaves_the_lane_directory_to_the_others(self, main: Path) -> None:
        worktree = lane(main, lanes="inside")
        other = lane(main, "second", lanes="inside")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert not worktree.exists()
        assert other.is_dir()
        assert (main / ".lanes" / ".gitignore").read_text() == "*\n"

    def test_a_lane_directory_inside_holding_anything_else_is_left(self, main: Path) -> None:
        worktree = lane(main, lanes="inside")
        (main / ".lanes" / "notes").write_text("mine\n")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert not worktree.exists()
        assert (main / ".lanes" / ".gitignore").exists()
        assert (main / ".lanes" / "notes").exists()
