import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "update_opencode_marketplace",
    ROOT / "scripts/update-opencode-marketplace.py",
)
assert SPEC is not None and SPEC.loader is not None
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _installed(packages):
    return json.dumps([{"id": package, "version": "1.0.0"} for package in packages])


def test_update_skips_missing_packages_and_verifies_installed(caplog):
    calls = []
    installed = _installed(["alvin/debugger", "alvin/validator"])

    def runner(args, **kwargs):
        calls.append(args)
        if "list" in args:
            return Result(stdout=installed)
        if "update" in args:
            return Result(stdout="ok")
        if "verify" in args:
            return Result(stdout=json.dumps([{"valid": True}]))
        raise AssertionError(args)

    assert module.main([], runner=runner) == 0
    updated = [args for args in calls if "update" in args]
    assert {args[args.index("update") + 1] for args in updated} == {
        "alvin/debugger",
        "alvin/validator",
    }
    assert "not installed" in caplog.text


def test_dry_run_does_not_update_or_verify(monkeypatch):
    calls = []
    installed = _installed(["alvin/debugger"])

    def runner(args, **kwargs):
        calls.append(args)
        if "list" in args:
            return Result(stdout=installed)
        raise AssertionError(f"unexpected command: {args}")

    assert module.main(["--dry-run"], runner=runner) == 0
    assert not any("update" in args for args in calls)
    assert not any("verify" in args for args in calls)


def test_verify_failure_exits_nonzero():
    installed = _installed(["alvin/debugger"])

    def runner(args, **kwargs):
        if "list" in args:
            return Result(stdout=installed)
        if "update" in args:
            return Result(stdout="ok")
        if "verify" in args:
            return Result(returncode=1, stdout="[]", stderr="bad digest")
        raise AssertionError(args)

    assert module.main([], runner=runner) == 1


def test_installed_versions_reads_manifest_nested_entries():
    def runner(args, **kwargs):
        if "list" in args:
            return Result(
                stdout=json.dumps(
                    [
                        {
                            "manifest": {
                                "id": "alvin/debugger",
                                "version": "1.0.0",
                            }
                        }
                    ]
                )
            )
        raise AssertionError(args)

    assert module._installed_versions(["node", "cli", "marketplace"], runner) == {
        "alvin/debugger": "1.0.0"
    }


def test_already_up_to_date_update_is_success():
    installed = _installed(["alvin/debugger"])

    def runner(args, **kwargs):
        if "list" in args:
            return Result(stdout=installed)
        if "update" in args:
            return Result(
                returncode=1,
                stdout="Marketplace package alvin/debugger@1.0.0 is already up to date",
            )
        if "verify" in args:
            return Result(stdout=json.dumps([{"valid": True}]))
        raise AssertionError(args)

    assert module.main([], runner=runner) == 0
