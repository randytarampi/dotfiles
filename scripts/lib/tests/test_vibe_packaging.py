"""Packaging and health checks for the optional Mistral Vibe CLI."""

import shutil
import subprocess
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / ".chezmoiscripts" / "run_onchange_16-install-vibe.sh.tmpl"
VERIFY_PATH = ROOT / "scripts" / "verify-config.py"


def _verify_module():
    spec = spec_from_file_location("verify_config_vibe", VERIFY_PATH)
    assert spec and spec.loader
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render(tmp_path):
    stamp = tmp_path / "calls.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "calls").write_text("", encoding="utf-8")
    shutil.copy(TEMPLATE, tmp_path / "template.sh.tmpl")
    chezmoi = shutil.which("chezmoi")
    assert chezmoi, "chezmoi is required to render the Vibe template"
    result = subprocess.run(
        [chezmoi, "execute-template", "--source", str(ROOT)],
        stdin=(tmp_path / "template.sh.tmpl").open(encoding="utf-8"),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    rendered = tmp_path / "install-vibe.sh"
    rendered.write_text(result.stdout, encoding="utf-8")
    rendered.chmod(0o755)
    return rendered, bindir, stamp


def _write(bindir, name, body):
    path = bindir / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _run(rendered, tmp_path, bindir, log, *, uname, gate="1", extra=None):
    log.write_text("", encoding="utf-8")
    _write(
        bindir,
        "uname",
        f"#!/usr/bin/env bash\nprintf '%s\\n' {uname!r}\n",
    )
    env = {
        "HOME": str(tmp_path / "home"),
        "PATH": f"{bindir}:/usr/bin:/bin:/usr/sbin:/sbin",
        "DOTFILES_RUN_VIBE_SETUP": gate,
        "VIBE_TEST_LOG": str(log),
    }
    env.update(extra or {})
    return subprocess.run(
        ["bash", str(rendered)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )


def _brew_stub(bindir, log, *, owns=True, prefix=None):
    _write(
        bindir,
        "brew",
        "#!/usr/bin/env bash\n"
        f'printf "brew %s\\n" "$*" >> "$VIBE_TEST_LOG"\n'
        'if [[ "$1" == "--prefix" ]]; then\n'
        f'  printf "%s\\n" "{prefix or bindir}"\n'
        "  exit 0\n"
        "fi\n" + ("exit 0\n" if owns else "exit 1\n"),
    )


def _uv_stub(bindir, log, *, owns=False, install_creates=(True, True), env_path=None):
    package_env = env_path or bindir
    script = (
        "#!/usr/bin/env bash\n"
        f'printf "uv %s\\n" "$*" >> "$VIBE_TEST_LOG"\n'
        'if [[ "$1" == "tool" && "$2" == "list" ]]; then\n'
        f'  [[ {str(owns).lower()} == "true" || -f "{bindir}/.uv-installed" ]] && printf "mistral-vibe v1.0.0 (%s)\\n- vibe (%s/vibe)\\n- vibe-acp (%s/vibe-acp)\\n" "{package_env}" "{bindir}" "{bindir}"\n'
        "  exit 0\n"
        "fi\n"
        'if [[ "$1" == "tool" && "$2" == "install" ]]; then\n'
        f'  touch "{bindir}/.uv-installed"\n'
        f'  [[ {str(install_creates[0]).lower()} == "true" ]] && printf "#!/bin/sh\\n" > "{bindir}/vibe" && chmod +x "{bindir}/vibe"\n'
        f'  [[ {str(install_creates[1]).lower()} == "true" ]] && printf "#!/bin/sh\\n" > "{bindir}/vibe-acp" && chmod +x "{bindir}/vibe-acp"\n'
        "  exit 0\n"
        "fi\n"
        'if [[ "$1" == "tool" && "$2" == "dir" ]]; then printf "%s\\n" "'
        + str(bindir)
        + '"; exit 0; fi\n'
        "exit 0\n"
    )
    _write(bindir, "uv", script)


def _vibe_bins(bindir):
    _write(bindir, "vibe", "#!/bin/sh\nexit 0\n")
    _write(bindir, "vibe-acp", "#!/bin/sh\nexit 0\n")


def _brew_bins(prefix):
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    _write(bin_dir, "vibe", "#!/bin/sh\nexit 0\n")
    _write(bin_dir, "vibe-acp", "#!/bin/sh\nexit 0\n")
    return bin_dir


def test_gate_off_does_no_work(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux", gate="0")
    assert result.returncode == 0
    assert "skipping Mistral Vibe install" in result.stdout + result.stderr
    assert log.read_text() == ""


def test_macos_requires_homebrew_owner_and_never_runs_uv(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _brew_stub(bindir, log, owns=False)
    _uv_stub(bindir, log)
    _vibe_bins(bindir)
    result = _run(rendered, tmp_path, bindir, log, uname="Darwin")
    assert result.returncode == 1
    output = result.stdout + result.stderr
    assert "not Homebrew-owned" in output
    assert "uv tool install" not in log.read_text()


def test_macos_homebrew_owned_requires_both_binaries(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    prefix = tmp_path / "brew-prefix"
    brew_bin = _brew_bins(prefix)
    _brew_stub(bindir, log, owns=True, prefix=prefix)
    result = _run(
        rendered,
        tmp_path,
        bindir,
        log,
        uname="Darwin",
        extra={"PATH": f"{brew_bin}:{bindir}:/usr/bin:/bin"},
    )
    assert result.returncode == 0
    assert "Homebrew" in result.stdout + result.stderr


def test_linux_skips_uv_when_homebrew_owns(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    prefix = tmp_path / "brew-prefix"
    brew_bin = _brew_bins(prefix)
    _brew_stub(bindir, log, owns=True, prefix=prefix)
    _uv_stub(bindir, log)
    result = _run(
        rendered,
        tmp_path,
        bindir,
        log,
        uname="Linux",
        extra={"PATH": f"{brew_bin}:{bindir}:/usr/bin:/bin"},
    )
    assert result.returncode == 0
    assert "Skipping uv install" in result.stdout + result.stderr
    assert "uv tool install" not in log.read_text()


def test_linux_uv_owned_install_is_idempotent(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _uv_stub(bindir, log, owns=True)
    _vibe_bins(bindir)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 0
    assert "already installed via uv tool" in result.stdout + result.stderr
    assert "uv tool install" not in log.read_text()


def test_linux_installs_and_confirms_both_entrypoints(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _uv_stub(bindir, log, owns=False, install_creates=(True, True))
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 0
    assert "uv tool install --python 3.14 mistral-vibe" in log.read_text()
    assert "vibe-acp=" in result.stdout
    assert "setup complete" in result.stdout


def test_linux_fails_when_installed_entrypoints_are_incomplete(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _uv_stub(bindir, log, owns=False, install_creates=(True, False))
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 1
    assert "vibe-acp=missing" in result.stdout + result.stderr


def test_linux_refuses_alternate_owner(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _uv_stub(bindir, log, owns=False)
    _vibe_bins(bindir)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 1
    assert "refusing to create a second owner" in result.stdout + result.stderr
    assert "uv tool install" not in log.read_text()


@pytest.mark.parametrize(
    "which_map,expected_rc,expected",
    [
        ({}, 1, "MISSING"),
        ({"vibe": "/bin/vibe"}, 1, "vibe-acp not found"),
        (
            {"vibe": "/bin/vibe", "vibe-acp": "/bin/vibe-acp"},
            0,
            "auth/backend state UNKNOWN",
        ),
    ],
)
def test_doctor_distinguishes_missing_unusable_and_present(
    monkeypatch, capsys, which_map, expected_rc, expected
):
    module = _verify_module()
    result = module.check_vibe_cli(
        {"DOTFILES_RUN_VIBE_SETUP": "1"}, which=lambda name: which_map.get(name)
    )
    assert result == expected_rc
    assert expected in capsys.readouterr().out


def test_doctor_skips_when_gate_off(capsys):
    module = _verify_module()
    assert module.check_vibe_cli({}, which=lambda name: "/bin/" + name) == 0
    assert "gate DOTFILES_RUN_VIBE_SETUP=0" in capsys.readouterr().out


def test_conflicting_brew_and_uv_owners_refuse_success(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _brew_stub(bindir, log, owns=True)
    _uv_stub(bindir, log, owns=True)
    _vibe_bins(bindir)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 1
    assert "Conflicting Mistral Vibe ownership" in result.stdout + result.stderr


def test_homebrew_path_shadowed_by_other_installation_fails(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    brew_prefix = tmp_path / "brew-prefix"
    (brew_prefix / "bin").mkdir(parents=True)
    for name in ("vibe", "vibe-acp"):
        tool = brew_prefix / "bin" / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    _brew_stub(bindir, log, owns=True, prefix=brew_prefix)
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    for name in ("vibe", "vibe-acp"):
        tool = shadow / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    env = {"SHADOW": str(shadow)}
    result = _run(
        rendered,
        tmp_path,
        bindir,
        log,
        uname="Darwin",
        extra={"PATH": f"{shadow}:{brew_prefix / 'bin'}:{bindir}:/usr/bin:/bin"},
    )
    assert result.returncode == 1
    assert "shadowing" in result.stdout + result.stderr


def test_missing_brew_install_fails_when_gate_enabled(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _brew_stub(bindir, log, owns=False)
    _uv_stub(bindir, log, owns=False)
    result = _run(rendered, tmp_path, bindir, log, uname="Darwin")
    assert result.returncode == 1
    assert "not installed via Homebrew" in result.stdout + result.stderr


def test_unowned_lone_vibe_acp_is_not_silently_ignored(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    _brew_stub(bindir, log, owns=False)
    _uv_stub(bindir, log, owns=False)
    _write(bindir, "vibe-acp", "#!/bin/sh\nexit 0\n")
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 1
    assert "vibe-acp=" in result.stdout + result.stderr
    assert "uv tool install" not in log.read_text()


def test_uv_tool_provenance_mismatch_is_rejected(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    other = tmp_path / "other-bin"
    other.mkdir()
    _write(other, "vibe", "#!/bin/sh\nexit 0\n")
    _write(other, "vibe-acp", "#!/bin/sh\nexit 0\n")
    _uv_stub(bindir, log, owns=True)
    result = _run(
        rendered,
        tmp_path,
        bindir,
        log,
        uname="Linux",
        extra={"PATH": f"{other}:{bindir}:/usr/bin:/bin"},
    )
    assert result.returncode == 1
    assert (
        "differently from the uv tool executable records"
        in result.stdout + result.stderr
    )


def test_uv_shared_bin_files_outside_package_env_are_rejected(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    package_env = tmp_path / "uv-tool-env"
    package_env.mkdir()
    _uv_stub(bindir, log, owns=True, env_path=package_env)
    _vibe_bins(bindir)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 1
    assert "outside it" in result.stdout + result.stderr


def test_uv_package_env_path_with_parentheses_is_accepted(tmp_path):
    rendered, bindir, log = _render(tmp_path)
    package_env = tmp_path / "user (work)" / "tools" / "mistral-vibe"
    env_bin = package_env / "bin"
    env_bin.mkdir(parents=True)
    for name in ("vibe", "vibe-acp"):
        actual = env_bin / name
        actual.write_text("#!/bin/sh\nexit 0\n")
        actual.chmod(0o755)
        link = bindir / name
        link.symlink_to(actual)
    _uv_stub(bindir, log, owns=True, env_path=package_env)
    result = _run(rendered, tmp_path, bindir, log, uname="Linux")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "package provenance verified" in result.stdout + result.stderr
