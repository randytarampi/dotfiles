# Local media capabilities and qualification

This guide covers how the repository describes, qualifies and routes local audio, image and video work across agent tools. It is the reference for the `audio`, `stt` and `tts` capability words, the behavioural media cache and the `detect-media.py` inspection command. Voice synthesis and the OpenCode Voice plugin stay documented in [voice.md](voice.md); tier assignment stays in [tiers.md](tiers.md).

## One vocabulary

A chat model may claim `completion`, `thinking`, `tools`, `vision` and `audio`. `audio` means the model accepts audio input in a chat completion and can be asked about it (hearing). It never denotes a speech service.

Speech services carry `stt` (audio to text) or `tts` (text to audio). They resolve through the speech-service discovery used by the voice and chat-frontend bundles, and they never enter chat role pools. The vocabulary and the per-engine mapping live in [scripts/lib/local_engines.py](../scripts/lib/local_engines.py) and [scripts/lib/omlx.py](../scripts/lib/omlx.py); consumers must not re-define it.

## Discovery is not proof

Engine metadata is discovery only. A model can advertise `vision` and reject images, or answer HTTP 200 while ignoring the audio payload. Behaviour is established by a bounded, discriminating request:

- Sight sends two solid-colour images and requires each answer to name the expected colour and not the other. A modality rejection is a definite failure; a timeout, authentication error, server error or empty body is unknown.
- Hearing uses one pinned prompt and accepts only a complete run over silence, a tone, noise, two order-swapped mixes, and two committed speech clips whose WAV hashes are verified and whose transcripts are hand-authored. Silence must be called silent and must not claim an audible event; tone and noise must be described as non-speech and not as silence; the mixes must be reported in order; each speech clip must match at least three of its distinguishing words. A fabricated answer fails. A missing fixture is unknown, not a pass. The check is a sanity check, not an audio benchmark.
- Evidence stores only short normalized answers. Audio bytes, prompts and full response bodies are never cached.

## Evidence cache

`detect-media.py qualify` writes `~/.local/share/dotfiles/local-capabilities/media.json`, a separate file beside the tool-and-thinking capability cache. The same owner-private directory and lock discipline apply.

An entry is reusable only when its metadata matches (freshness, probe revision, endpoint) and its engine and model identity matches. Identity means the engine version plus the model digest and size for Ollama, or the served identifier, model path and estimated size for oMLX. A caller that cannot supply the complete identity gets `unknown`, not a cached claim. Freshness and expiry are tracked per feature, so a rerun that observes one modality cannot extend another one's evidence, and an unknown rerun writes nothing. Only definite outcomes are written; incomplete identities are not written at all. Cache reads fail closed to `unknown` when the file is malformed or not owner-private.

Failed sight evidence may remove a metadata-granted `vision` capability from tier candidates, including `solo`; it never adds a capability that the metadata did not grant. Acoustic failures do not change tier selection; they only remove the acoustic route. An absent or stale cache leaves the route unverified.

## Routes and degradation

`scripts/detect-media.py routes` prints the current local routes without writing or running inference. `--json` returns the full structure. Each route carries `operation`, `provider`, `model`, `kind`, `endpoint`, a `state` and a three-state `features` map for image, audio and video so later probes and intents can grow without new plumbing. Speech discovery uses `available`; inference routes use `qualified`, `unverified` or `unsupported`. Endpoints must be loopback; a configured non-local URL is never published as a local route.

- Speech to text: a direct oMLX `audio_stt` model first, then `whisper-cli` on `PATH`, otherwise `unsupported`. The v1 report does not select a gateway alias or a cloud model.
- Text to speech: informational list of discovered `audio_tts` models; synthesis routing stays with the voice and chat-frontend paths.
- Vision and acoustics: the merged local chat pool, with speech, embedding, reranker and decision models excluded. Qualified routes sort before unverified ones, then by size. Models with failed evidence are omitted.
- No cloud fallback and no cross-engine failover. `local` is not a privacy boundary by itself: a loopback endpoint can forward to a cloud provider, so the serving engine's own configuration decides. The route report names the engine it found, not a guarantee about what that engine forwards.

When an engine or model is missing, the state is `unsupported` or the route is absent; configuration must degrade explicitly rather than selecting a different modality.

## Using it from an agent tool

The command is the shared interface. Tools with projected skills can call it directly; the media inspection skill documents the invocation. A tool without a skill can still run `detect-media.py routes --json` and report the result. Do not add per-tool audio semantics: the capability words and the evidence states are the contract.

## Portability and limits

Engine adapters are discovered at runtime, so another machine may have Ollama only, oMLX only, a different model set, or no local engine. The probes do not assume this host's models, names or memory. The committed speech fixtures are synthetic and small so the check can run offline; they are not a quality benchmark. Other operating systems and very small machines are not exercised by this repository's tests.

The sight check proves colour recognition at two pixels' worth of evidence, not OCR, diagram reading or fine detail. The hearing check samples short clips; it cannot prove a whole-file transcription, speaker diarization or background-noise performance. Video-with-audio intent composition is a follow-up; until then, video is represented only by the `video` feature slot and must be treated as unsupported.

Tests for this layer use fake transports and never call a live engine or a cloud provider. Acceptance on a real host is recorded separately and does not change the meaning of the committed checks.
