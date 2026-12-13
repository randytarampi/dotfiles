---
name: inspect-media
description: "Inspect a local audio, image or video file with qualified local routes; use when asked to transcribe audio, describe a screenshot or image, inspect a screen recording or mp4, hear, or extract dialogue, visual or acoustic evidence from media."
---

# Local media inspection

Use this skill when the user asks what is in a local media file, to transcribe it, describe its visuals, sample its audio, or compose audio-visual evidence. This is local-only: do not send the file or its audio to a cloud service.

## Run

`_dot--inspect-media <path> --intent dialogue|vision|acoustics|av --json`

Resolve `_dot--inspect-media` on `PATH` (the installer creates `~/.dotfiles/bin/_dot--inspect-media`), or run `scripts/inspect-media.py` from the dotfiles checkout. Do not run an unrelated `inspect-media` from `PATH`.

- Defaults: a 30 s window, three sampled frames and up to three 4 s acoustic samples. Use `--start` and `--duration` to move the window; the maximum is 60 s.
- `--dry-run` prints the plan and route states without extraction or inference.
- `--cache PATH` reads qualification evidence from a non-default cache.
- Exit 0 means every requested arm was served. Exit 1 means at least one requested arm was unavailable or failed. Exit 2 is a usage error. `av` requires dialogue, vision and acoustics.

## Rules

- Treat `qualified`, `unverified` and `unsupported` as evidence states. Do not dispatch an unverified route yourself, and do not claim a modality works because metadata advertises it.
- Report the window and sample timestamps with every observation. Sampled audio or frames are not whole-file coverage; never generalise them to the whole file.
- Do not claim speech in silence or background noise. A failed arm stays failed.
- Audio is local and ephemeral; the command stores no media or transcript. It accepts only local files and refuses network protocols. Do not paste media or long transcripts into public artifacts without the user's consent.
- If the command or a local route is missing, say so plainly and offer to qualify routes with `detect-media.py qualify`.

See `docs/media.md` in the dotfiles repository for the capability vocabulary, the qualification contract and route semantics.

- The default output is a derived-evidence-safe digest: no verbatim transcript, acoustic descriptions replaced by lengths, visual and acoustic descriptions replaced by lengths, within a 4 KiB budget. Use `--release-derived` only after the owner consents and has set `DOTFILES_MEDIA_RELEASE=1`; a cloud-hosted parent must never request it or set that variable.
