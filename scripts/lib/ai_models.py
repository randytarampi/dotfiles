def resolve_model(pattern, available_models):
    """
    Given a prefix pattern and a list of available model IDs, find the best match.
    - pattern: str pattern to search (e.g. 'gpt-4')
    - available_models: list of available model strings
    Returns: best matching model ID.
    """
    # Exact match
    if pattern in available_models:
        return pattern

    # Prefix match - prefer the match with the longest name
    best = ""
    for m in available_models:
        if m.startswith(pattern):
            if not best or len(m) > len(best):
                best = m

    if best:
        return best

    # Fallback: return the pattern as-is
    return pattern


def strip_provider_prefix(model_name):
    """Strip provider prefixes like 'omlx/' and 'ollama/' from model names."""
    if "/" in model_name:
        return model_name.split("/", 1)[1]
    return model_name


def normalize_provider_model(provider, model_name):
    """Remove only a matching leading provider segment from a model reference."""
    prefix = f"{provider}/"
    if model_name.startswith(prefix) and model_name[len(prefix) :]:
        return model_name[len(prefix) :]
    return model_name


# Known locally-served specialized model families (decision, STT/TTS/STS,
# embedding, rerank, conversion). Matched as lowercase name prefixes so the
# guard works on untyped discovery records: Ollama discovery emits only
# name/size/provider and the healthy `ollama show` lookup never supplies a
# model_type, so typed metadata alone cannot distinguish a specialized model
# from a legacy chat model. Names outside this list stay eligible (typed
# metadata still governs them); add an entry when a new specialized family is
# deployed. The chat gateway catalogue and Junie pool filters have no
# dedicated modality seats, so these names are excluded there unconditionally.
SPECIALIZED_MODEL_NAME_PREFIXES = (
    "strands-decider",
    "clef",
    "d1-omni",
    "whisper",
    "qwen3-asr",
    "cohere-transcribe",
    "qwen3-tts",
    "chatterbox",
    "gemma4audio",
    "embeddinggemma",
    "nomic-embed",
    "mxbai-embed",
    "snowflake-arctic-embed",
    "voyage-code",
    "bge-m3",
    "bge-reranker",
    "jina-reranker",
    "jina-embeddings",
    "markitdown",
    "s3tokenizer",
)

# chatterbox-multilingual-v3 failed the 2026-10-16 oMLX TTS probe: plain
# /v1/audio/speech returned HTTP 500, "No conditionals available..."
# (conds.safetensors missing from the model directory). On 2026-11-06,
# chatterbox-turbo-4bit qualified on oMLX 0.7.3 with a plain payload, HTTP 200,
# and an approximately 52 KB WAV response.
KNOWN_UNQUALIFIED_TTS_PREFIXES = ("chatterbox-multilingual-v3",)


def is_known_unqualified_tts(model_name):
    """Return True for TTS model families not qualified for default use."""
    return (model_name or "").lower().startswith(KNOWN_UNQUALIFIED_TTS_PREFIXES)


def is_specialized_model_name(model_name):
    """True when the model name is a known specialized (non-chat) model family.

    Names may be HuggingFace-namespaced (e.g. "mlx-community--S3TokenizerV2");
    the full name and the trailing "--" segment are both tested, so cached
    repositories like "models--mlx-community--Whisper-large" still match the
    specialized prefix.
    """
    name = (model_name or "").lower()
    if name.startswith(SPECIALIZED_MODEL_NAME_PREFIXES):
        return True
    if "--" in name:
        segment = name.rsplit("--", 1)[-1]
        return segment.startswith(SPECIALIZED_MODEL_NAME_PREFIXES)
    return False


def is_ollama_decision_model_name(model_name):
    """True when the model name is the known decision (routing) model family."""
    return (model_name or "").lower().startswith("strands-decider")


# Ordered local modality preferences (best first).
#
# oMLX serves *aliases*, not canonical checkpoint names: the served ids are
# ``cohere-transcribe``, ``jina-reranker``, ``embeddinggemma-2``, ``d1-omni``
# and friends. Curated order beats discovery order (and beats the ``pinned``
# flag) because discovery order changes whenever a model directory is
# unmounted. A name earlier in the list wins even when a later, still-served
# model is pinned.
# Owner-selected chat aliases. oMLX stores ``additional_aliases`` in admin
# order, which is not the curated contract: for example the Flint checkpoint
# lists ``flint-v1`` before the shorter ``flint`` alias. Keep the named aliases
# stable when the owner reorders or adds aliases.
LOCAL_ALIAS_PREFERENCES = (
    "flint",
    "qwen4",
    "lfm3-omni",
    "mellum-2-thinking",
    "mistral-5-nano",
)


LOCAL_MODALITY_PREFERENCES = {
    "audio_stt": ("cohere-transcribe", "qwen3-asr", "whisper", "parakeet"),
    "audio_tts": ("qwen3-tts", "chatterbox", "macos-say"),
    "reranker": ("jina-reranker", "jina-reranker-v3-mlx", "bge-reranker"),
    "embedding": ("embeddinggemma-2", "embeddinggemma", "nomic-embed", "mxbai-embed"),
    "decision": ("d1-omni", "strands-decider", "clef"),
}

# Curated predecessor replacement: when the replacement alias is served, the
# predecessor is no longer published or selected. Keys and values are compared
# case-insensitively on the trailing path segment so both an alias
# (``qwen3-asr``) and a canonical checkpoint id (``Qwen3-ASR-1.7B-8bit``) match.
# A distinct fallback checkpoint may share a replacement's modality. Keep the
# fallback checkpoint itself published; only a duplicate spelling is suppressed,
# and only when the fallback alias is also present.
LOCAL_MODALITY_FALLBACK_ALIASES = {
    "cohere-transcribe": "qwen3-asr",
}


LOCAL_MODALITY_PREDECESSORS = {
    # ``qwen3-asr`` is a distinct checkpoint and stays published as the STT
    # fallback; only its canonical spelling is suppressed while Cohere is
    # served. Removing the fallback on catalogue presence alone would strand
    # clients when Cohere is listed but fails qualification.
    "cohere-transcribe": ("Qwen3-ASR-1.7B-8bit",),
    "jina-reranker": ("jina-reranker-v3-mlx",),
    "qwen3-tts": ("qwen3-tts-12hz", "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"),
}


def bare_model_name(model_name):
    """Return the trailing path segment of a provider-qualified model ref."""
    name = (model_name or "").strip()
    return name.rsplit("/", 1)[-1] if "/" in name else name


def modality_preference(modality):
    """Return the curated ordered preference tuple for a modality (may be empty)."""
    return LOCAL_MODALITY_PREFERENCES.get(modality, ())


def _preference_token_match(lowered, candidate):
    """True when ``candidate`` names ``lowered`` as a whole token prefix."""
    if not lowered.startswith(candidate):
        return False
    rest = lowered[len(candidate) :]
    return not rest or not (rest[0].isalnum())


def modality_preference_rank(model_name, modality):
    """Return the curated rank of a model within a modality.

    ``0`` is best. Names outside the curated list rank after every preferred
    name, so an unknown candidate can never outrank a preferred one. The most
    specific candidate wins, so ``jina-reranker-v3-mlx`` ranks below the
    ``jina-reranker`` alias even though it shares its prefix. Canonical
    checkpoint ids (``Qwen3-ASR-1.7B-8bit``) and engine-tagged names
    (``embeddinggemma-2:740m-mxfp8``) match through their token prefix.
    """
    preference = modality_preference(modality)
    if not preference:
        return len(preference)
    lowered = bare_model_name(model_name).lower()
    matches = [
        (len(candidate), index)
        for index, candidate in enumerate(preference)
        if _preference_token_match(lowered, candidate.lower())
    ]
    if matches:
        return max(matches)[1]
    # A canonical upstream name carries the alias somewhere inside it; the
    # alias still selects the curated slot.
    embedded = [
        (len(candidate), index)
        for index, candidate in enumerate(preference)
        if candidate.lower() in lowered
    ]
    if embedded:
        return max(embedded)[1]
    return len(preference)


def preferred_modality_replacements(available_names=()):
    """Return ``{predecessor: replacement}`` pairs whose replacement is present.

    Suppression only applies when the replacement itself is served, so a
    catalogue outage cannot silently drop the only working model.
    """
    present = {bare_model_name(name).lower() for name in available_names}
    suppressed = {}
    for replacement, predecessors in LOCAL_MODALITY_PREDECESSORS.items():
        if replacement.lower() not in present:
            continue
        fallback = LOCAL_MODALITY_FALLBACK_ALIASES.get(replacement)
        if fallback and fallback.lower() not in present:
            # Without the served fallback alias, the canonical spelling is the
            # only remaining STT alternative; do not remove it.
            continue
        for predecessor in predecessors:
            suppressed[predecessor.lower()] = replacement
    return suppressed


def is_suppressed_modality_predecessor(model_name, available_names=()):
    """True when the name is a curated predecessor whose replacement is served."""
    return bare_model_name(model_name).lower() in preferred_modality_replacements(
        available_names=available_names
    )


def modality_preference_key(model_name, modality):
    """Return ``(rank, exact_alias_rank)`` for a curated modality preference.

    The rank uses token-prefix matching so canonical checkpoint ids still
    classify. Exact served aliases win ties against their canonical
    counterparts, keeping generated configs on the alias contract.
    """
    preference = modality_preference(modality)
    lowered = bare_model_name(model_name).lower()
    exact = next(
        (
            index
            for index, candidate in enumerate(preference)
            if lowered == candidate.lower()
        ),
        len(preference),
    )
    return (modality_preference_rank(model_name, modality), exact)


def ordered_by_modality_preference(models, modality, key=None):
    """Stable-sort model dicts (or strings) by curated modality preference."""
    key = key or (
        lambda item: item.get("name", "") if isinstance(item, dict) else str(item)
    )
    return sorted(models, key=lambda item: modality_preference_key(key(item), modality))
