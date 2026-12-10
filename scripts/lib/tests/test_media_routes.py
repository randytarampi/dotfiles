import media_routes as routes

MODELS = [
    {"name": "cold", "provider": "omlx", "size_gb": 3.0},
    {"name": "big", "provider": "omlx", "size_gb": 33.0},
    {"name": "same", "provider": "ollama", "size_gb": 5.0},
    {"name": "same", "provider": "omlx", "size_gb": 10.0},
]
EVIDENCE = {
    ("omlx", "big"): {"vision": True, "audio": True, "reasons": {}},
    ("omlx", "same"): {"vision": True, "audio": True, "reasons": {}},
    ("omlx", "cold"): {"vision": None, "audio": None, "reasons": {}},
    ("ollama", "same"): {
        "vision": False,
        "audio": None,
        "reasons": {"vision": "silence fabrication"},
    },
}
DETAILS = {"capabilities": ["completion", "tools", "vision", "audio"]}


def prepare(monkeypatch, audio=(), pool=None, evidence=None):
    monkeypatch.delenv("DOTFILES_USE_LOCAL_OMLX", raising=False)
    monkeypatch.setattr(routes.local_engines, "audio_models", lambda provider: audio)
    monkeypatch.setattr(
        routes.local_engines, "active_engines", lambda: ["omlx", "ollama"]
    )

    def discovery(provider, include_cloud=False):
        records = [model for model in (pool or []) if model.get("provider") == provider]
        return type(
            "Discovery",
            (),
            {"status": "ok_models", "records": tuple(records), "reason": ""},
        )()

    monkeypatch.setattr(routes.local_engines, "iter_engine_discovery", discovery)
    monkeypatch.setattr(
        routes.local_engines,
        "local_endpoint_for",
        lambda provider, protocol: ("http://localhost/v1", None),
    )
    monkeypatch.setattr(
        routes.tier_resolve,
        "get_model_details",
        lambda name, provider="ollama": DETAILS,
    )
    monkeypatch.setattr(
        routes.media_probe,
        "cached_media_evidence",
        lambda provider, name, endpoint, cache_path=None, api_key_env=None: (
            evidence or EVIDENCE
        ).get((provider, name), {"vision": None, "audio": None, "reasons": {}}),
    )


def test_stt_prefers_omlx_and_reports_tts(monkeypatch):
    prepare(
        monkeypatch,
        audio=[
            {"name": "asr", "model_type": "audio_stt"},
            {"name": "say", "model_type": "audio_tts"},
        ],
    )
    value = routes.resolve_media_routes()
    assert value.stt.provider == "omlx" and value.stt.model == "asr"
    assert value.stt.kind == "http"
    assert [route.model for route in value.tts] == ["say"]
    assert value.tts[0].endpoint == "http://localhost/v1"
    assert not value.vision and not value.acoustic


def test_stt_falls_back_to_whisper_then_unsupported(monkeypatch):
    prepare(monkeypatch)
    monkeypatch.setattr(
        routes.shutil, "which", lambda name: "/usr/local/bin/whisper-cli"
    )
    assert routes.resolve_media_routes().stt.model == "whisper-cli"

    monkeypatch.setenv("DOTFILES_USE_LOCAL_OMLX", "false")
    monkeypatch.setattr(
        routes.local_engines,
        "audio_models",
        lambda provider: (_ for _ in ()).throw(AssertionError("opted out")),
    )
    monkeypatch.setattr(routes.shutil, "which", lambda name: None)
    assert routes.resolve_media_routes().stt.state == "unsupported"


def test_vision_and_acoustic_states_order_and_features(monkeypatch):
    prepare(monkeypatch, pool=MODELS)
    value = routes.resolve_media_routes()
    assert [(r.provider, r.model, r.state) for r in value.vision] == [
        ("omlx", "big", "qualified"),
        ("omlx", "same", "qualified"),
        ("omlx", "cold", "unverified"),
    ]
    assert [(r.provider, r.model, r.state) for r in value.acoustic] == [
        ("omlx", "big", "qualified"),
        ("omlx", "same", "qualified"),
        ("ollama", "same", "unverified"),
        ("omlx", "cold", "unverified"),
    ]
    big = value.vision[0]
    assert big.features == {"image": True, "audio": True, "video": None}
    assert big.operation == "vision" and big.kind == "http"


def test_cached_false_removes_vision_and_no_cloud_pool(monkeypatch):
    prepare(monkeypatch, pool=MODELS)
    value = routes.resolve_media_routes()
    assert ("ollama", "same") not in {(r.provider, r.model) for r in value.vision}
    assert ("omlx", "same") in {(r.provider, r.model) for r in value.vision}
    assert all(r.provider in {"ollama", "omlx"} for r in value.vision)


def test_decision_and_embedding_models_are_never_media_routes(monkeypatch):
    models = [
        {"name": "strands-decider:2b", "provider": "ollama", "size_gb": 2.0},
        {"name": "embeddinggemma-2:740m-mxfp8", "provider": "ollama", "size_gb": 1.0},
        {"name": "vision", "provider": "omlx", "size_gb": 4.0},
    ]
    prepare(monkeypatch, pool=models)

    def details(name, provider="ollama"):
        if name.startswith("embedding"):
            return {"capabilities": ["embedding", "vision", "audio"]}
        if name.startswith("strands"):
            return {"capabilities": ["decision", "thinking"]}
        return DETAILS

    monkeypatch.setattr(routes.tier_resolve, "get_model_details", details)
    value = routes.resolve_media_routes()
    assert {(r.provider, r.model) for r in value.vision} == {("omlx", "vision")}
    assert {(r.provider, r.model) for r in value.acoustic} == {("omlx", "vision")}


def test_non_loopback_endpoint_is_never_a_route(monkeypatch):
    prepare(
        monkeypatch,
        audio=[{"name": "asr", "model_type": "audio_stt"}],
        pool=MODELS,
    )
    monkeypatch.setattr(
        routes.local_engines,
        "local_endpoint_for",
        lambda provider, protocol: ("https://remote.example/v1", "KEY"),
    )
    monkeypatch.setattr(routes.shutil, "which", lambda name: None)
    value = routes.resolve_media_routes()
    assert value.stt.state == "unsupported"
    assert not value.vision and not value.acoustic


def test_local_only_pool_skips_remote_engines(monkeypatch):
    monkeypatch.setattr(
        routes.local_engines, "active_engines", lambda: ["ollama", "omlx"]
    )
    monkeypatch.setattr(
        routes.local_engines,
        "local_endpoint_for",
        lambda provider, protocol: (
            ("http://127.0.0.1:11434/v1", None)
            if provider == "ollama"
            else ("https://remote.example/v1", "OMLX_API_KEY")
        ),
    )
    called = []

    def iter_models(provider, include_cloud=False):
        called.append(provider)
        return []

    monkeypatch.setattr(routes.local_engines, "iter_engine_models", iter_models)
    routes.local_engines.merged_local_pool(include_cloud=False, local_only=True)
    assert called == ["ollama"]
