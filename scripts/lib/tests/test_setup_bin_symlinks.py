"""Hermetic parity tests for setup-bin-symlinks.py."""

import importlib.util
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def setup_script():
    spec = importlib.util.spec_from_file_location(
        "setup_bin_symlinks", ROOT / "setup-bin-symlinks.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def source_dir(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "alpha.py").write_text("print('alpha')\n")
    (source / "beta.sh").write_text("#!/bin/sh\n")
    return source


def test_creates_scripts_and_command_symlinks(
    monkeypatch, tmp_path, source_dir, setup_script
):
    monkeypatch.setattr(
        setup_script.Path, "home", staticmethod(lambda: tmp_path / "home")
    )

    assert setup_script.setup_bin_symlinks(source_dir) == 0

    dotfiles = tmp_path / "home" / ".dotfiles"
    assert (dotfiles / "scripts").is_symlink()
    assert (dotfiles / "scripts").resolve() == source_dir
    assert (dotfiles / "bin" / "_dot--alpha").resolve() == source_dir / "alpha.py"
    assert (dotfiles / "bin" / "_dot--beta").resolve() == source_dir / "beta.sh"


def test_rerun_is_idempotent(setup_script, monkeypatch, tmp_path, source_dir):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))

    setup_script.setup_bin_symlinks(source_dir)
    links_before = {
        path.name: path.readlink() for path in (home / ".dotfiles" / "bin").iterdir()
    }
    assert setup_script.setup_bin_symlinks(source_dir) == 0
    links_after = {
        path.name: path.readlink() for path in (home / ".dotfiles" / "bin").iterdir()
    }
    assert links_after == links_before


def test_existing_symlink_is_skipped_or_updated(
    monkeypatch, tmp_path, source_dir, setup_script
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    bin_dir = home / ".dotfiles" / "bin"
    bin_dir.mkdir(parents=True)
    same = bin_dir / "_dot--alpha"
    same.symlink_to(source_dir / "alpha.py")
    changed = bin_dir / "_dot--beta"
    changed.symlink_to(source_dir / "alpha.py")

    setup_script.setup_bin_symlinks(source_dir)

    assert same.resolve() == source_dir / "alpha.py"
    assert changed.resolve() == source_dir / "beta.sh"


def test_existing_file_matches_shell_failure(
    monkeypatch, tmp_path, source_dir, setup_script
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    bin_dir = home / ".dotfiles" / "bin"
    bin_dir.mkdir(parents=True)
    existing = bin_dir / "_dot--alpha"
    existing.write_text("not a symlink\n")

    with pytest.raises(FileExistsError):
        setup_script.setup_bin_symlinks(source_dir)
    assert existing.read_text() == "not a symlink\n"


def test_dry_run_writes_nothing(monkeypatch, tmp_path, source_dir, setup_script):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))

    assert setup_script.setup_bin_symlinks(source_dir, dry_run=True) == 0
    assert not home.exists()


def test_relative_source_dir_creates_absolute_targets(
    monkeypatch, tmp_path, source_dir, setup_script
):
    monkeypatch.setattr(
        setup_script.Path, "home", staticmethod(lambda: tmp_path / "home")
    )
    monkeypatch.chdir(tmp_path)
    relative = source_dir.relative_to(tmp_path)
    setup_script.setup_bin_symlinks(str(relative))
    assert (tmp_path / "home/.dotfiles/bin/_dot--alpha").readlink().is_absolute()


def test_missing_source_refuses_without_writing(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(tmp_path / "missing")

    assert not home.exists()


def test_invalid_source_file_refused(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    plain_file = tmp_path / "not-a-directory"
    plain_file.write_text("x\n")

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(plain_file)

    assert not home.exists()


def test_empty_source_refused(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    empty = tmp_path / "empty"
    empty.mkdir()

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(empty)

    assert not home.exists()


def test_dry_run_refuses_invalid_source(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(tmp_path / "missing", dry_run=True)

    assert not home.exists()


def test_dangling_alias_is_repaired(setup_script, monkeypatch, tmp_path, source_dir):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    alias = dotfiles / "scripts"
    alias.symlink_to(tmp_path / "gone")

    assert setup_script.setup_bin_symlinks(source_dir) == 0

    assert alias.resolve() == source_dir
    assert (dotfiles / "bin" / "_dot--alpha").resolve() == source_dir / "alpha.py"


def test_refusal_preserves_dangling_alias(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    alias = dotfiles / "scripts"
    alias.symlink_to(tmp_path / "gone")

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(tmp_path / "missing")

    assert alias.readlink() == tmp_path / "gone"


def test_python_wins_shared_stem(setup_script, monkeypatch, tmp_path, source_dir):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    python_script = source_dir / "tool.py"
    python_script.write_text("print('tool')\n")
    (source_dir / "tool.sh").write_text("#!/bin/sh\n")

    assert setup_script.setup_bin_symlinks(source_dir) == 0
    link = home / ".dotfiles" / "bin" / "_dot--tool"
    assert link.resolve() == python_script

    assert setup_script.setup_bin_symlinks(source_dir) == 0
    assert link.resolve() == python_script


def test_case_ambiguous_bases_refused(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    source = tmp_path / "source"
    source.mkdir()
    (source / "Tool.py").write_text("print('upper')\n")
    (source / "tool.sh").write_text("#!/bin/sh\n")

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(source)

    assert not home.exists()


def test_stem_ending_in_sh_keeps_distinct_links(
    setup_script, monkeypatch, tmp_path, source_dir
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    shell_script = source_dir / "tool.sh"
    shell_script.write_text("#!/bin/sh\n")
    python_script = source_dir / "tool.sh.py"
    python_script.write_text("print('tool')\n")

    assert setup_script.setup_bin_symlinks(source_dir) == 0

    bin_dir = home / ".dotfiles" / "bin"
    assert (bin_dir / "_dot--tool").resolve() == shell_script
    assert (bin_dir / "_dot--tool.sh").resolve() == python_script


def test_unverifiable_alias_refused(setup_script, monkeypatch, tmp_path, source_dir):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    first = dotfiles / "loop-one"
    second = dotfiles / "loop-two"
    first.symlink_to(second)
    second.symlink_to(first)
    alias = dotfiles / "scripts"
    alias.symlink_to(first)

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(source_dir)

    assert alias.readlink() == first
    assert not (dotfiles / "bin").exists()


def test_refusal_reports_dangling_alias(
    setup_script, monkeypatch, tmp_path, source_dir, caplog
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    alias = dotfiles / "scripts"
    alias.symlink_to(tmp_path / "gone")

    with caplog.at_level(logging.INFO):
        assert setup_script.setup_bin_symlinks(source_dir, dry_run=True) == 0
    assert "Would repair scripts symlink" in caplog.text
    assert "dangling scripts symlink" not in caplog.text
    caplog.clear()

    with pytest.raises(setup_script.SourceRefusedError):
        setup_script.setup_bin_symlinks(tmp_path / "missing")
    assert "dangling scripts symlink" in caplog.text


def test_dangling_alias_repair_is_logged(
    setup_script, monkeypatch, tmp_path, source_dir, caplog
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    (dotfiles / "scripts").symlink_to(tmp_path / "gone")

    with caplog.at_level(logging.INFO):
        assert setup_script.setup_bin_symlinks(source_dir) == 0

    assert "Repaired scripts symlink" in caplog.text


def test_rerun_reports_zero_created(
    setup_script, monkeypatch, tmp_path, source_dir, caplog
):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    assert setup_script.setup_bin_symlinks(source_dir) == 0
    caplog.clear()

    with caplog.at_level(logging.INFO):
        assert setup_script.setup_bin_symlinks(source_dir) == 0

    assert "0 created" in caplog.text


def test_installed_link_and_shell_shim_execute(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    assert setup_script.setup_bin_symlinks(ROOT) == 0

    link = home / ".dotfiles" / "bin" / "_dot--setup-bin-symlinks"
    assert link.resolve() == ROOT / "setup-bin-symlinks.py"
    env = {**os.environ, "HOME": str(home)}
    assert (
        subprocess.run(
            [str(link), "--help"], capture_output=True, text=True, env=env
        ).returncode
        == 0
    )

    shim = tmp_path / "shim"
    shim.symlink_to(ROOT / "setup-bin-symlinks.sh")
    assert (
        subprocess.run(
            [str(shim), "--help"], capture_output=True, text=True, env=env
        ).returncode
        == 0
    )


def test_cli_refusal_exits_one_and_writes_nothing(setup_script, monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(setup_script.Path, "home", staticmethod(lambda: home))
    dotfiles = home / ".dotfiles"
    dotfiles.mkdir(parents=True)
    alias = dotfiles / "scripts"
    alias.symlink_to(tmp_path / "gone")
    env = {**os.environ, "HOME": str(home)}

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "setup-bin-symlinks.py"),
            str(tmp_path / "missing"),
        ],
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 1
    assert "source directory not found" in result.stderr
    assert "dangling scripts symlink" in result.stderr
    assert alias.readlink() == tmp_path / "gone"
    assert not (dotfiles / "bin").exists()
