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

An entry is reusable only when its metadata matches (freshness, probe revision, endpoint) and its engine and model identity matches. Identity means the engine version plus the model digest and size for Ollama, or the served identifier, model path and estimated size for oMLX. A caller that cannot supply a complete positive identity cannot claim a cached pass; a recorded negative is retained until the identity changes. Freshness and expiry are tracked per feature, so a rerun that observes one modality cannot extend another one's evidence, and an unknown rerun writes nothing. Only definite outcomes are written; incomplete identities are not written at all. Cache reads fail closed to `unknown` when the file is malformed or not owner-private.

Failed sight evidence may remove a metadata-granted `vision` capability from tier candidates, including `solo`; it never adds a capability that the metadata did not grant. Acoustic failures do not change tier selection; they only remove the acoustic route. An absent or stale cache leaves the route unverified.

## Routes and degradation

`scripts/detect-media.py routes` prints the current local routes without writing or running inference. `--json` returns the full structure. Each route carries `operation`, `provider`, `model`, `kind`, `endpoint`, a `state` and a three-state `features` map for image, audio and video so later probes and intents can grow without new plumbing. Speech discovery uses `available`; inference routes use `qualified`, `unverified` or `unsupported`. Endpoints must be loopback; a configured non-local URL is never published as a local route.

- Speech to text: a direct oMLX `audio_stt` model first, then `whisper-cli` on `PATH`, otherwise `unsupported`. The v1 report does not select a gateway alias or a cloud model.
- Text to speech: informational list of discovered `audio_tts` models; synthesis routing stays with the voice and chat-frontend paths.
- Vision and acoustics: the merged local chat pool, with speech, embedding, reranker and decision models excluded. Qualified routes sort before unverified ones, then by size. Models with failed evidence are omitted.
- No cloud fallback and no cross-engine failover. Discovery itself is limited to loopback engines: an engine whose configured endpoint is not local is skipped before any request, so a remote host never receives the provider credential. `local` is not a privacy boundary by itself: a loopback endpoint can forward to a cloud provider, so the serving engine's own configuration decides. The route report names the engine it found, not a guarantee about what that engine forwards.

When an engine or model is missing, the state is `unsupported` or the route is absent; configuration must degrade explicitly rather than selecting a different modality.

## Intent inspection

`scripts/inspect-media.py` turns the route report into bounded observations for a local file. It accepts a path and `--intent dialogue|vision|acoustics|av`:

- Image input supports `vision` only; audio supports `dialogue` or `acoustics`; video supports all four intents.
- The default window is 30 s from the start and is capped at 60 s. `--start` and `--duration` move it; the command reports the window and the file duration with every result. A window shorter than 0.5 s cannot produce an acoustic sample; the plan says so and a live acoustics/av inspection is incomplete rather than successful.
- Vision samples three frames by default and acoustics samples up to three 4 s pieces of the window. Timestamps are reported in file time. By default audio and visual observations are separate samples and are not frame-accurate alignment. When the chosen route carries current paired evidence (see below), `av` sends one image+audio request per acoustic sample, serialised image-before-audio, and reports the visual observation and the acoustic observation from that single answer.
- Only `qualified` vision and acoustic routes are dispatched. Discovered speech-to-text is `available` and is used directly; a failed transcription is reported as failed. Missing routes are never replaced with a different modality. `av` requires dialogue, vision and acoustics; a missing arm keeps the served arms and exits 1.
- Media input must be a local regular file with a supported extension. `ffmpeg` and `ffprobe` run with a file-only protocol whitelist, so playlists and network protocols are refused; images are normalised to PNG before inference.
- `--dry-run` prints the plan, the selected routes and the planned timestamps without extraction or inference. `--json` prints the bounded digest; `--release-derived` includes the transcript and acoustic descriptions within the serialized budget.
- Exit status is 0 when every requested arm was served, 1 when an arm was unavailable or failed, and 2 for a usage error.
- Output withholds the verbatim transcript unless `--release-derived` is explicitly requested; it includes the window, endpoint segment timing, sampled visual timing and lengths, acoustic timing and lengths, and a limitations list. `--release-derived` adds transcript, visual and acoustic description text, still size-bounded; it requires `DOTFILES_MEDIA_RELEASE=1` as an explicit owner authorization, and the default output withholds the absolute path. Nothing is cached: transcripts and media stay ephemeral.

The shared `inspect-media` skill documents the invocation for projected tools. It instructs the agent to report evidence states, the window and sample timestamps, and never to generalise samples to whole-file claims. Tools without the skill can run the same command; there are no per-tool audio semantics.

### Paired image+audio qualification

Same-request image and audio conditioning is a separate capability from the unary sight and hearing checks, with its own probe revision (`m12`; unary `m11` records remain valid). `scripts/qualify-paired-av.py --provider omlx --model <inference-visible-id> --step qualification` is owner-run and loopback-only: it sends twelve equal-length paired cases (red/blue × tone/silence, three runs each), nine omitted-modality controls, and three audio-first observations, capped at 30 requests for one route. The image is always serialised before the audio; the reversed order is recorded as the known failure where this engine drops the audio, with transport errors counted separately, and it is not part of the pass criteria. A second invocation with `--step comparison` scores paired conditioning against separate sampling on three held-out cases; each live step stays within 30 requests. Both steps require current unary sight and hearing evidence for the same engine identity (`scripts/detect-media.py qualify`); an identity change or stale unary record refuses. `--apply` copies the media cache to `media.json.pre-paired` first and then writes the m12 evidence; the default plans/probes without writing. Evidence expires after seven days or when the unary identity changes.

Ordinary `--intent av` uses paired dispatch only when the selected route has both current qualification and a current comparison showing a higher score than separate sampling with no clip worse. Otherwise it samples separately, and a failed paired request is reported rather than retried through another order. Paired dispatch does not replace a dedicated vision model for frames or change dialogue transcription.

## Using it from an agent tool

The command is the shared interface. Tools with projected skills can call it directly; the media inspection skill documents the invocation. A tool without a skill can still run `detect-media.py routes --json` and report the result. Do not add per-tool audio semantics: the capability words and the evidence states are the contract.

Skill availability is not guaranteed: tools discover skills progressively, and a delegated or differently configured session may not expose `inspect-media`; the local command remains the fallback interface. Consent is cooperative — the local-only rule binds the agent, not the file. For private or possibly private media, the session must run locally and use the skill or the local command. If the session's locality or provider cannot be established, or neither interface is available, do not substitute an ad-hoc transcription or frame extraction and do not pass the file to another session; offer the owner the local `scripts/inspect-media.py` command instead. Public or synthetic files are unaffected.

## Portability and limits

Engine adapters are discovered at runtime, so another machine may have Ollama only, oMLX only, a different model set, or no local engine. The probes do not assume this host's models, names or memory. The committed speech fixtures are synthetic and small so the check can run offline; their WAV hashes are verified but the transcript/keyword mapping is hand-authored, not machine-verified. They are not a quality benchmark. Other operating systems and very small machines are not exercised by this repository's tests.

The sight check proves colour recognition at two pixels' worth of evidence, not OCR, diagram reading or fine detail. The hearing check samples short clips; it cannot prove a whole-file transcription, speaker diarization or background-noise performance. Video-with-audio composition is implemented as a sampled plan: a 30 s default window capped at 60 s, three frames and up to three 4 s acoustic samples, with dialogue text only on explicit release. It is not native video decoding, a whole-file transcript or frame-accurate alignment. Paired conditioning is claimed only after the separate qualification and comparison above.

Tests for this layer use fake transports and never call a live engine or a cloud provider. Acceptance on a real host is recorded separately and does not change the meaning of the committed checks.
