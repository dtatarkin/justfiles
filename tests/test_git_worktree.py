import os
import shutil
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


def just(
    cwd: Path,
    *args: str,
    lanes: str | None = None,
    check: str | None = None,
    extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a recipe with `WORKTREE_LANES` and `WORKTREE_LAND_CHECK` set to `lanes` and `check`.

    Either left as None is unset, whatever the caller's is; `extra` overrides the rest.
    """
    env = {
        k: v for k, v in os.environ.items() if k not in {"WORKTREE_LANES", "WORKTREE_LAND_CHECK"}
    }
    if lanes is not None:
        env["WORKTREE_LANES"] = lanes
    if check is not None:
        env["WORKTREE_LAND_CHECK"] = check
    env.update(extra or {})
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


def unreachable_submodule(main: Path, tmp_path: Path) -> None:
    """Commit a submodule to `main` whose URL no longer answers a new worktree's init."""
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "commit", "-q", "--allow-empty", "-m", "init")
    git(main, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
    git(main, "commit", "-q", "-m", "submodule")
    shutil.rmtree(source)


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

    @pytest.mark.parametrize("lanes", ["beside", "inside"])
    def test_a_failed_submodule_init_leaves_nothing_behind(
        self, main: Path, tmp_path: Path, lanes: str
    ) -> None:
        unreachable_submodule(main, tmp_path)
        result = just(main, "worktree-add", "lane", "main", "-b", "lane", lanes=lanes)
        assert result.returncode == 1
        assert "worktree-add: submodule init failed" in result.stderr
        assert not (main / ".lanes").exists()
        assert not (main.parent / "repo.lanes").exists()
        assert git(main, "branch", "--list", "lane") == ""
        assert "lane" not in git(main, "worktree", "list")

    def test_a_failed_submodule_init_keeps_a_branch_it_did_not_create(
        self, main: Path, tmp_path: Path
    ) -> None:
        unreachable_submodule(main, tmp_path)
        git(main, "branch", "-f", "other", "main")
        result = just(main, "worktree-add", "lane", "other")
        assert result.returncode == 1
        assert not (main.parent / "repo.lanes").exists()
        assert git(main, "branch", "--list", "other") != ""

    def test_a_failed_submodule_init_leaves_the_other_lanes(
        self, main: Path, tmp_path: Path
    ) -> None:
        first = lane(main, "first", lanes="inside")
        unreachable_submodule(main, tmp_path)
        result = just(main, "worktree-add", "lane", "main", "-b", "lane", lanes="inside")
        assert result.returncode == 1
        assert first.is_dir()
        assert (main / ".lanes" / ".gitignore").exists()
        assert not (main / ".lanes" / "lane").exists()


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

    @pytest.mark.parametrize("lanes", ["beside", "inside"])
    def test_the_last_lane_takes_the_links_beside_it(
        self, main: Path, tmp_path: Path, lanes: str
    ) -> None:
        sibling = tmp_path / "sibling"
        sibling.mkdir()
        (sibling / "kept").write_text("kept\n")
        worktree = lane(main, lanes=lanes)
        (worktree.parent / "sibling").symlink_to(sibling)
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)
        assert not worktree.parent.exists()
        assert (sibling / "kept").read_text() == "kept\n"

    def test_a_lane_leaves_the_links_to_the_others(self, main: Path, tmp_path: Path) -> None:
        sibling = tmp_path / "sibling"
        sibling.mkdir()
        worktree = lane(main)
        other = lane(main, "second")
        link = worktree.parent / "sibling"
        link.symlink_to(sibling)
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert not worktree.exists()
        assert other.is_dir()
        assert link.is_symlink()

    def test_a_lane_directory_holding_a_file_keeps_its_links(
        self, main: Path, tmp_path: Path
    ) -> None:
        sibling = tmp_path / "sibling"
        sibling.mkdir()
        worktree = lane(main)
        link = worktree.parent / "sibling"
        link.symlink_to(sibling)
        (worktree.parent / "notes").write_text("mine\n")
        result = just(main, "worktree-land", "lane")
        assert result.returncode == 0, result.stderr
        assert not worktree.exists()
        assert link.is_symlink()
        assert (worktree.parent / "notes").read_text() == "mine\n"


class TestWorktreeLandCheck:
    def test_runs_the_check_in_the_lane_even_over_nothing(self, main: Path, tmp_path: Path) -> None:
        worktree = lane(main)
        ran = tmp_path / "ran"
        result = just(main, "worktree-land", "lane", check=f"pwd > {ran}")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)
        assert ran.read_text().strip() == str(worktree)

    def test_an_empty_check_lands_as_without_one(self, main: Path) -> None:
        worktree = lane(main)
        result = just(main, "worktree-land", "lane", check="")
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)

    def test_a_failed_check_leaves_the_lane_rebased_and_the_trunk_unmoved(self, main: Path) -> None:
        worktree = lane(main)
        git(main, "commit", "-q", "--allow-empty", "-m", "elsewhere")
        trunk = git(main, "rev-parse", "main")
        result = just(main, "worktree-land", "lane", check="false")
        assert result.returncode == 1
        assert "the check failed: false" in result.stderr
        assert git(main, "rev-parse", "main") == trunk
        assert worktree.is_dir()
        assert git(worktree, "branch", "--show-current") == "lane"
        assert git(worktree, "rev-parse", "HEAD~1") == trunk

    def test_a_check_leaving_tracked_files_dirty_fails(self, main: Path) -> None:
        worktree = lane(main)
        (worktree / "file").write_text("committed\n")
        git(worktree, "add", "file")
        git(worktree, "commit", "-q", "-m", "file")
        trunk = git(main, "rev-parse", "main")
        result = just(main, "worktree-land", "lane", check="echo changed > file")
        assert result.returncode == 1
        assert "the check left uncommitted work" in result.stderr
        assert "echo changed > file" in result.stderr
        assert git(main, "rev-parse", "main") == trunk
        assert worktree.is_dir()

    def test_the_check_runs_outside_the_main_checkout_environment(
        self, main: Path, tmp_path: Path
    ) -> None:
        worktree = lane(main)
        seen = tmp_path / "seen"
        path = os.pathsep.join([str(main / ".venv" / "bin"), str(main), os.environ["PATH"]])
        result = just(
            main,
            "worktree-land",
            "lane",
            check=f'printf "%s\\n" "${{VIRTUAL_ENV-unset}}" "$PATH" > {seen}',
            extra={"VIRTUAL_ENV": str(main / ".venv"), "PATH": path},
        )
        assert result.returncode == 0, result.stderr
        assert landed(main, worktree)
        virtual_env, lane_path = seen.read_text().splitlines()
        assert virtual_env == "unset"
        assert lane_path == os.environ["PATH"]
