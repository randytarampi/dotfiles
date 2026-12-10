import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "detect_media", ROOT / "detect-media.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


IDENTITY = {
    "endpoint": "http://localhost/v1",
    "version": "test",
    "digest": "abc123",
    "size": 123456,
    "identity_complete": True,
}


def prepare(monkeypatch, module, models, details, sight, hearing=None):
    monkeypatch.setattr(
        module.local_engines,
        "merged_local_pool",
        lambda include_cloud=False, local_only=False: models,
    )
    monkeypatch.setattr(
        module.tier_resolve,
        "get_model_details",
        lambda name, provider="ollama": details,
    )
    monkeypatch.setattr(
        module.local_engines,
        "local_endpoint_for",
        lambda provider, protocol: ("http://localhost/v1", None),
    )
    monkeypatch.setattr(
        module.media_probe,
        "engine_identity",
        lambda provider, endpoint, model, api_key_env=None: dict(IDENTITY),
    )
    monkeypatch.setattr(module.media_probe, "probe_sight", sight)
    if hearing is None:
        monkeypatch.setattr(
            module.media_probe,
            "probe_hearing",
            lambda *a, **k: pytest.fail("hearing must not run for a vision-only model"),
        )
    else:
        monkeypatch.setattr(module.media_probe, "probe_hearing", hearing)


def test_help_and_invalid_flag():
    module = load_script()
    with pytest.raises(SystemExit) as exc:
        module.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        module.main(["routes", "--wat"])
    assert exc.value.code == 2


def test_routes_json(monkeypatch, capsys):
    module = load_script()
    fake = type(
        "R",
        (),
        {
            "as_dict": lambda self: {
                "stt": None,
                "tts": (),
                "vision": (),
                "acoustic": (),
            }
        },
    )()
    monkeypatch.setattr(module.media_routes, "resolve_media_routes", lambda: fake)
    assert module.main(["routes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["vision"] == []


def test_dry_run_never_probes_or_writes(monkeypatch, tmp_path):
    module = load_script()
    cache = tmp_path / "media.json"
    prepare(
        monkeypatch,
        module,
        [{"name": "vision-model", "provider": "omlx", "size_gb": 3.0}],
        {"capabilities": ["completion", "vision"]},
        lambda *a, **k: pytest.fail("dry run must not probe"),
    )
    assert module.main(["qualify", "--dry-run", "--cache", str(cache)]) == 0
    assert not cache.exists()


def test_qualify_writes_and_reads_bound_evidence(monkeypatch, tmp_path):
    module = load_script()
    cache = tmp_path / "media.json"
    prepare(
        monkeypatch,
        module,
        [{"name": "vision-model", "provider": "omlx", "size_gb": 3.0}],
        {"capabilities": ["completion", "vision"]},
        lambda *a, **k: module.media_probe.MediaProbeOutcome(True, "both colours"),
    )
    assert module.main(["qualify", "--cache", str(cache)]) == 0
    entry = json.loads(cache.read_text())["models"]["omlx/vision-model"]
    assert entry["results"]["vision"]["passed"] is True
    assert entry["identity"]["digest"] == "abc123"


def test_all_unknown_reports_failure(monkeypatch, tmp_path):
    module = load_script()
    prepare(
        monkeypatch,
        module,
        [{"name": "vision-model", "provider": "omlx", "size_gb": 3.0}],
        {"capabilities": ["completion", "vision"]},
        lambda *a, **k: module.media_probe.MediaProbeOutcome(None, "timeout"),
    )
    assert module.main(["qualify", "--cache", str(tmp_path / "media.json")]) == 1


def test_no_candidates_reports_failure(monkeypatch):
    module = load_script()
    prepare(monkeypatch, module, [], {"capabilities": []}, lambda *a, **k: None)
    assert module.main(["qualify"]) == 1
