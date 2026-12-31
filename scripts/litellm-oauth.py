#!/usr/bin/env python3
"""Interactively bootstrap a LiteLLM OAuth provider and verify inference."""

import argparse
import os
import subprocess  # nosec B404 - used only for the managed LiteLLM interpreter.
import sys
import json
import tempfile
from pathlib import Path
import stat
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from env import load_env


def litellm_python():
    return Path("~/.local/share/litellm/venv/bin/python").expanduser()


def cache_path(provider):
    if provider == "github_copilot":
        directory = Path(
            os.environ.get(
                "GITHUB_COPILOT_TOKEN_DIR", "~/.config/litellm/github_copilot"
            )
        ).expanduser()
        return directory / os.environ.get("GITHUB_COPILOT_API_KEY_FILE", "api-key.json")
    directory = Path(
        os.environ.get("CHATGPT_TOKEN_DIR", "~/.config/litellm/chatgpt")
    ).expanduser()
    return directory / os.environ.get("CHATGPT_AUTH_FILE", "auth.json")


PROVIDERS = ("github_copilot", "chatgpt")
MODELS = {
    "github_copilot": "github_copilot/gpt-6.1-terra",
    "chatgpt": "chatgpt/gpt-6.1-terra",
}


def classify_probe_failure(returncode, output):
    """Classify known subscription denials and retryable transport artifacts.

    Keep transient markers narrow: recognized API errors, network failures,
    rate limits, and Cloudflare challenge evidence only.
    """
    text = str(output or "").lower()
    if "is not supported when using codex with a chatgpt account" in text:
        return "entitlement"
    if "unknown items in responses api response" in text:
        return "artifact"
    if "permissiondeniederror" in text and any(
        marker in text
        for marker in ("__cf_chl", "cf-chl", "cloudflare", "challenge-platform")
    ):
        return "artifact"
    if any(
        marker in text
        for marker in ("ratelimiterror", "429", "timeout", "connectionerror")
    ):
        return "artifact"
    if any(marker in text for marker in ("litellm", "openai")) and any(
        marker in text
        for marker in ("<html", "<!doctype html", "challenge-platform", "cf-chl")
    ):
        return "artifact"
    return "unknown"


def verify_chatgpt_openai_models(
    python=None,
    refs=None,
    verified_path=None,
    deferred_path=None,
    run=None,
    sleep=time.sleep,
):
    """Verify each registry OpenAI ID interactively and atomically persist successes."""
    if refs is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
        import litellm_config

        refs = litellm_config._registry_model_refs()
    model_ids = sorted(
        {
            ref.split("/", 1)[1]
            for ref in refs
            if isinstance(ref, str) and ref.startswith("openai/")
        }
    )
    python = Path(python or litellm_python())
    target = Path(
        verified_path
        or Path.home() / ".local/share/litellm/chatgpt_verified_models.json"
    )
    deferred_target = Path(
        deferred_path
        or Path.home() / ".local/share/litellm/chatgpt_deferred_models.json"
    )
    runner = run or subprocess.run
    # The gateway consumer rejects symlinks, insecure modes, malformed JSON
    # and non-ID values. Never turn a report it would reject into "verified"
    # evidence merely because this run's probe was inconclusive. Preserve
    # user-owned untrusted reports instead of overwriting them.
    for path in (target, deferred_target):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            print(
                "ERROR: refusing to replace a non-file or symlinked OAuth report.",
                file=sys.stderr,
            )
            return [], False
    existing = set()
    if target.exists():
        try:
            if stat.S_IMODE(target.stat().st_mode) != 0o600:
                raise ValueError("report permissions are not 0600")
            values = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(values, list) or any(
                not isinstance(model_id, str) or not model_id or "/" in model_id
                for model_id in values
            ):
                raise ValueError("report is not a list of unprefixed model IDs")
            existing = set(values)
        except (OSError, ValueError, TypeError):
            print(
                "ERROR: existing verified-model report is not a trusted "
                "mode-0600 JSON ID list; refusing to overwrite it.",
                file=sys.stderr,
            )
            return [], False
    for path in (target, deferred_target):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.parent.chmod(0o700)
    verified = []
    deferred = {"entitlement": [], "artifact": []}
    unknown = []
    for model_id in model_ids:
        code = (
            "import litellm; "
            f"response = litellm.completion(model={'chatgpt/' + model_id!r}, "
            "messages=[{'role':'user','content':'Reply with one character.'}], max_tokens=16); "
            "assert response"
        )
        failure_class = None
        for attempt in range(3):
            try:
                result = runner(
                    [str(python), "-c", code],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    verified.append(model_id)
                    print(f"openai/{model_id}: VERIFIED — inference succeeded")
                    break
                output = "\n".join((result.stdout or "", result.stderr or ""))
                failure_class = classify_probe_failure(result.returncode, output)
            except OSError as error:
                failure_class = "unknown"
                output = str(error)
            if failure_class == "artifact" and attempt < 2:
                sleep(10)
                continue
            if failure_class in deferred:
                deferred[failure_class].append(model_id)
                print(f"openai/{model_id}: DEFERRED ({failure_class})")
            else:
                unknown.append(model_id)
                print(f"openai/{model_id}: FAILED — unknown probe failure")
            break
    # Unknown errors and exhausted transient artifacts are both inconclusive:
    # neither can revoke an earlier successful verification. This is especially
    # important after removing the old "unknown -> return without writing"
    # behaviour: a mixed run must not discard previous transient-failure ids.
    # Explicit entitlement denials and registry removals still revoke ids.
    verified_this_run = sorted(verified)
    preserved_unknown = sorted(existing & set(unknown))
    preserved_artifact = sorted(existing & set(deferred["artifact"]))
    preserved = sorted(set(preserved_unknown) | set(preserved_artifact))
    if unknown:
        print(
            "Unknown probe failures; kept previous ids for: "
            + (", ".join(preserved_unknown) or "none")
            + " (probes: "
            + ", ".join(sorted(unknown))
            + ")"
        )
    if preserved_artifact:
        print(
            "Transient probe artifacts; kept previously verified ids for: "
            + ", ".join(preserved_artifact)
        )
    verified = sorted(set(verified_this_run) | set(preserved))
    dropped = sorted(existing - set(verified))
    if dropped:
        print(
            "WARNING: verified model coverage shrank; dropped ids: "
            + ", ".join(dropped)
        )

    def atomic_json(path, payload):
        fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(payload, output)
                output.write("\n")
            os.replace(temp_path, path)
            os.chmod(path, 0o600)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    atomic_json(target, verified)
    atomic_json(
        deferred_target, {key: sorted(value) for key, value in deferred.items()}
    )
    summary = [
        "ChatGPT subscription probe summary:",
        "  Verified this run: " + (", ".join(verified_this_run) or "none"),
        "  Preserved from prior verification (not reconfirmed): "
        + (", ".join(preserved) or "none"),
        "  Routed ids after reconciliation: " + (", ".join(verified) or "none"),
        "  Deferred entitlement: "
        + (", ".join(sorted(deferred["entitlement"])) or "none"),
        "  Deferred artifact: " + (", ".join(sorted(deferred["artifact"])) or "none"),
        "  Rerun `make deploy` to regenerate and clear verified refs from preflight coverage.",
    ]
    if not verified:
        summary.insert(
            0,
            "WARNING: no models verified via subscription transport; all refs remain deferred (honest red in preflight).",
        )
    print("\n".join(summary))
    return verified, True


def main(argv=None):
    os.umask(0o077)
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True, choices=PROVIDERS)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the bootstrap steps without authenticating or writing",
    )
    args = parser.parse_args(argv)
    if args.dry_run:
        provider = args.provider
        model = MODELS[provider]
        sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
        import litellm_config

        refs = litellm_config._registry_model_refs()
        model_ids = sorted(
            {
                ref.split("/", 1)[1]
                for ref in refs
                if isinstance(ref, str) and ref.startswith("openai/")
            }
        )
        print(
            "Dry-run: no authentication, probes or writes were performed.\n"
            f"Provider: {provider}\n"
            f"Cache: {cache_path(provider)}\n"
            f"Main probe model: {model}\n"
            f"Models to verify via chatgpt transport ({len(model_ids)}): "
            + (", ".join(model_ids) or "none")
            + "\nVerified report: "
            + str(Path.home() / ".local/share/litellm/chatgpt_verified_models.json")
            + "\nDeferred report: "
            + str(Path.home() / ".local/share/litellm/chatgpt_deferred_models.json")
        )
        return 0
    python = litellm_python()
    if not python.is_file():
        print(
            "LiteLLM virtualenv Python is unavailable; run LiteLLM setup first.",
            file=sys.stderr,
        )
        return 2
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        print(
            "Refusing OAuth bootstrap without an interactive terminal.", file=sys.stderr
        )
        return 2
    provider = args.provider
    cache = cache_path(provider)
    cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache.parent.chmod(0o700)
    print(
        f"Provider: {provider}\nCache: {cache}\n"
        "WARNING: a device-code URL and authorization code may be shown; complete login only if you initiated it.",
        flush=True,
    )
    code = (
        "import sys; "
        f"from litellm.llms.{provider}.authenticator import Authenticator; "
        "auth = Authenticator(); "
        "getattr(auth, 'get_api_key', auth.get_access_token)()"
    )
    result = subprocess.run(  # nosec B603 - managed interpreter and internally generated code.
        [str(python), "-c", code], check=False
    )
    if result.returncode:
        print(f"OAuth login failed (exit {result.returncode}).", file=sys.stderr)
        return 1
    hardened = False
    for path in (cache.parent, cache):
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
            expected = 0o700 if path.is_dir() else 0o600
            if mode & 0o077 or (path.is_dir() and mode != expected):
                path.chmod(expected)
                hardened = True
        except OSError:
            pass
    if hardened:
        print("Hardened OAuth cache permissions (directory 0700, file 0600).")
    model = MODELS[provider]
    verification = (
        "import litellm; "
        f"response = litellm.completion(model={model!r}, messages=[{{'role':'user','content':'Reply with one character.'}}], max_tokens=16); "
        "print('Verification request succeeded:', bool(response))"
    )
    result = subprocess.run(  # nosec B603 - managed interpreter and internally generated verification.
        [str(python), "-c", verification], check=False, capture_output=True, text=True
    )
    main_probe_unknown = False
    if provider == "chatgpt" and result.returncode != 0:
        try:
            probe_output = "\n".join((result.stdout or "", result.stderr or ""))
            probe_class = classify_probe_failure(result.returncode, probe_output)
        except AttributeError:
            probe_class = "unknown"
        if probe_class == "entitlement":
            print(
                f"WARNING: main probe model {model} is unavailable via ChatGPT subscription; continuing with per-model verification."
            )
            result.returncode = 0
        elif probe_class == "artifact":
            # Transient main-probe artifacts (rate limits, Cloudflare
            # challenges, empty responses) are retried per-model below;
            # reserving exit 1 for the unknown class only.
            print(
                "WARNING: main probe hit a transient artifact; per-model verification will retry."
            )
            result.returncode = 0
        else:
            main_probe_unknown = True
    if result.returncode == 0:
        print("Verification request succeeded.")
    elif provider == "github_copilot":
        # A valid OAuth cache can still reject one preferred model because of
        # plan, policy or adapter differences. Record that as UNKNOWN instead
        # of turning it into an authentication failure; the cache remains
        # usable only after a bounded provider/model request succeeds.
        probe_output = "\n".join((result.stdout or "", result.stderr or ""))
        probe_class = classify_probe_failure(result.returncode, probe_output)
        print(
            "Verification request UNKNOWN: "
            f"{model} was rejected or unreachable ({probe_class}); "
            "OAuth login succeeded and the cache is saved, but entitlement/adapter "
            "acceptance is not qualified."
        )
        return 0
    else:
        print("Verification request failed.")
    if provider == "chatgpt":
        _, models_verified = verify_chatgpt_openai_models(python)
        return 0 if models_verified and not main_probe_unknown else 1
    return 0 if result.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
