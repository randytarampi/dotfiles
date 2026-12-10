import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "inspect_media", ROOT / "inspect-media.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_help_and_invalid_flag():
    module = load_script()
    with pytest.raises(SystemExit) as exc:
        module.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        module.main(["--wat"])
    assert exc.value.code == 2


def test_invalid_window_exits_2(monkeypatch, tmp_path):
    module = load_script()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(module.media_intents, "probe_duration", lambda *a, **k: 5.0)
    assert module.main([str(media), "--duration", "61"]) == 2


def test_dry_run_prints_json_and_exits_0(monkeypatch, tmp_path, capsys):
    module = load_script()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(module.media_intents, "probe_duration", lambda *a, **k: 10.0)
    monkeypatch.setattr(
        module.media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: module.media_intents.media_routes.MediaRoutes(
            stt=None, tts=(), vision=(), acoustic=()
        ),
    )
    assert module.main([str(media), "--dry-run", "--json"]) == 0
    value = json.loads(capsys.readouterr().out)
    assert value["dry_run"] is True
    assert value["window"]["duration"] == 10.0


def test_incomplete_inspection_exits_1(monkeypatch, tmp_path, capsys):
    module = load_script()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(
        module.media_intents,
        "inspect_media",
        lambda *a, **k: {
            "ok": False,
            "path": str(media),
            "kind": "video",
            "intent": "av",
            "routes": {},
            "limitations": [],
        },
    )
    assert module.main([str(media)]) == 1
    assert "incomplete" in capsys.readouterr().out


def test_dry_run_text_plan_does_not_require_an_ok_field(monkeypatch, tmp_path, capsys):
    module = load_script()
    monkeypatch.setattr(
        module.media_intents,
        "inspect_media",
        lambda *a, **k: {
            "dry_run": True,
            "path": "clip.mp4",
            "kind": "video",
            "intent": "av",
            "window": {"start": 0.0, "duration": 30.0, "file_duration": 60.0},
            "routes": {"stt": None, "vision": None, "acoustic": None},
            "planned": {"vision_timestamps": [10.0, 20.0], "acoustic_samples": []},
            "limitations": [],
        },
    )
    assert module.main([str(tmp_path / "clip.mp4"), "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "Plan:" in output and "Planned frames" in output


def _load_cli():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "inspect-media.py"
    spec = importlib.util.spec_from_file_location("inspect_media_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_digest_withholds_transcript_and_stays_below_budget():
    cli = _load_cli()
    result = {
        "ok": True,
        "dialogue": {"state": "ok", "text": "secret " * 5000},
        "vision": [{"timestamp": 1.0, "state": "ok", "description": "x" * 500}],
        "acoustics": [
            {"start": 0.0, "end": 1.0, "state": "ok", "description": "y" * 500}
        ],
        "limitations": ["keep this limitation"],
        "routes": {},
        "window": {},
        "kind": "audio",
        "path": "x",
        "intent": "av",
        "dry_run": False,
    }
    bounded = cli._bounded(result, False)
    assert bounded["dialogue"]["text"] is None
    assert bounded["dialogue"]["text_chars"] == len("secret " * 5000)
    assert len(json.dumps(bounded, indent=2, sort_keys=True).encode()) <= 4096
    assert "keep this limitation" in bounded["limitations"]
    assert bounded["derived_evidence_released"] is False
    released = cli._bounded(result, True)
    assert released["dialogue"]["text"].startswith("secret")


def test_default_digest_redacts_segment_text_and_honours_the_budget():
    result = {
        "path": "/tmp/x.mp4",
        "kind": "video",
        "intent": "av",
        "window": {"start": 0.0, "duration": 30.0, "file_duration": 30.0},
        "dry_run": False,
        "routes": {},
        "dialogue": {
            "text": "a" * 200,
            "segments": [
                {"start": float(i), "end": float(i + 1), "text": "sentence " + "b" * 80}
                for i in range(40)
            ],
        },
        "vision": [
            {"timestamp": float(i), "description": "d" * 400} for i in range(20)
        ],
        "acoustics": [
            {"start": float(i), "end": float(i + 1), "description": "e" * 400}
            for i in range(20)
        ],
        "limitations": [],
        "ok": True,
    }
    module = load_script()
    bounded = module._bounded(result, False)
    encoded = json.dumps(bounded, indent=2, sort_keys=True)
    assert len(encoded.encode()) <= module.MAX_SERIALIZED_BYTES
    assert bounded["dialogue"]["text"] is None
    assert all("text" not in segment for segment in bounded["dialogue"]["segments"])
    assert all("text_chars" in segment for segment in bounded["dialogue"]["segments"])
    assert all(
        observation.get("description") is None
        and observation.get("description_chars", 0) > 0
        for observation in bounded["acoustics"]
    )
    assert "sentence" not in encoded
    assert "e" * 20 not in encoded
    assert len(encoded.encode()) == bounded["serialized_bytes"]


def test_digest_stays_bounded_for_a_pathological_path():
    module = load_script()
    result = {
        "path": "x" * 20000,
        "kind": "video",
        "intent": "av",
        "window": {"start": 0, "duration": 1, "file_duration": 1},
        "dry_run": False,
        "routes": {},
        "dialogue": None,
        "vision": [],
        "acoustics": [],
        "limitations": ["y" * 20000],
        "ok": False,
    }
    bounded = module._bounded(result, False)
    encoded = json.dumps(bounded, indent=2, sort_keys=True)
    assert len(encoded.encode()) <= module.MAX_SERIALIZED_BYTES
    assert bounded["truncated"] is True


def test_default_digest_withholds_the_absolute_path():
    module = load_script()
    result = {
        "path": "/Users/owner/private/clip.mp4",
        "kind": "video",
        "intent": "vision",
        "window": {"start": 0.0, "duration": 1.0, "file_duration": 1.0},
        "dry_run": False,
        "routes": {},
        "dialogue": None,
        "vision": [],
        "acoustics": [],
        "limitations": [],
        "ok": True,
    }
    bounded = module._bounded(result, False)
    assert bounded["path"] == "<withheld>"
    assert bounded["path_chars"] == len(result["path"])
