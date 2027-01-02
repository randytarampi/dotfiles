import hashlib
import re
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[3] / "dot_dotfiles/shell/.env.example"
# Baseline protects ordered environment keys and defaults while retired
# access gates are checked separately. Refreshed for the single commented,
# empty DOTFILES_GEMINI_LITELLM_MODEL opt-in on 2026-11-07; refreshed again for
# the 2026-11-09 reorder that returns the stranded global deployment/Phase 4
# gate lines to the '== Deployment phases and service gates ==' block.
# 2026-11-14: new commented, default-off DOTFILES_RUN_OPENWEBUI_EMBEDDING_INVENTORY
# operator-only read-only inspection gate in the Open WebUI section (#85).
# 2026-11-15: commented, default-off DOTFILES_CODEX_PROFILES_V2 gate (#216);
# retain exact ordering and defaults in the protected assignment fingerprint.
# 2026-11-16: DOTFILES_ROLE_MODELS comment updated to document the
# role@pattern=model scoped role-model override syntax.
# 2026-11-17: optional, default-off DOTFILES_RUN_CONTEXT_MODE_SETUP gate
# for the @latest OpenCode Context Mode plugin.
# 2026-11-18: Open WebUI/Terminal and LiteLLM version pins plus the four
# Tether-related, commented service-default overrides; no active assignments.
# 2026-11-19: removed the two commented Mozart entries (the router setup gate
# and its config path) when the router retired; no other assignment line
# changed, added or reordered.
# 2026-11-27: retire the redundant Linux package sub-gate; the environment
# template is byte-identical to the pre-#406 version at 440e04d9.
# 2026-12-28: LiteLLM 1.108.26 -> 1.108.35 (LTS), Open WebUI 0.14.0 -> 0.14.3
# and Open Terminal 0.17.20 -> 0.19.4 pin bumps; baseline refreshed.
# 2026-12-11: removed the Idea and Xcode MCP registration lanes.
# 2026-12-12: added the opt-in retired MCP cleanup gate.
# 2026-12-13: added the commented, default-off DOTFILES_USE_DIRECT_MEDIA_FALLBACK
# gate for the gated direct-local speech route when the gateway serves none (#451).
# 2026-12-15: added the commented, empty DOTFILES_CODEX_ROOT_MODEL override for
# the gateway-routed Codex root; empty preserves repair-only behaviour (#216).
# 2026-12-25: added the commented, default-on DOTFILES_REUSE_LOCAL_OVERRIDES
# gate for local override anchor expansion.
# 2026-12-25: added the commented 120-second speech probe allowances for
# Open WebUI and Paseo.
# 2026-12-30: added the commented, default-off DOTFILES_RUN_VIBE_SETUP gate
# and DOTFILES_MISTRAL_REGION provider default for Mistral Vibe.
# 2026-12-31: updated commented preset examples to the renamed ollama-chatgpt value.
# 2027-01-01: added commented default-off DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS.
# 2027-01-02: grouped and sorted env template keys (project section aligned with
# docs/project-env.example; LiteLLM provider eligibility/credentials/client keys organized).
BASELINE_ASSIGNMENTS_SHA256 = (
    "140d883bcd7e7f251846f741745605033b0341367f9da2ac92770e1134daaaaa"
)
ASSIGNMENT = re.compile(rb"^\s*(#\s*)?(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=.*$")


def assignment_records(content):
    records = []
    for line in content.splitlines():
        match = ASSIGNMENT.match(line)
        if match:
            records.append((bool(match.group(1)), line))
    return records


# New quality-input keys intentionally stay outside the frozen historical
# assignment list, and receive separate default-off/secret-empty checks.
OPTIONAL_QUALITY_KEYS = (
    b"ARTIFICIAL_ANALYSIS_API_KEY",
    b"BENCHLM_DATA_KEY",
    b"DOTFILES_USE_MODEL_EVIDENCE_RANKING",
    b"DOTFILES_MODEL_EVIDENCE_MAP",
)

REMOTE_GATES = (
    b"DOTFILES_RUN_TAILSCALE_ACCESS_SETUP",
    b"DOTFILES_RUN_PASEO_SETUP",
    b"DOTFILES_RUN_PASEO_WEB_SETUP",
    b"DOTFILES_RUN_PASEO_PLUGINS_SETUP",
    b"DOTFILES_RUN_PASEO_DAEMON_SETUP",
    b"DOTFILES_RUN_PASEO_ACP_SETUP",
    b"DOTFILES_RUN_PASEO_MCP_SETUP",
    b"DOTFILES_RUN_PASEO_VOICE_SETUP",
    b"DOTFILES_RUN_PASEO_METADATA_SETUP",
    b"DOTFILES_RUN_PASEO_HERMES_ACP_SETUP",
    b"DOTFILES_PASEO_RELAY",
    b"DOTFILES_OPENWEBUI_PUBLIC",
)


def baseline_records(content):
    """Freeze upstream assignments while checking opt-in gates separately."""
    return [
        (commented, line)
        for commented, line in assignment_records(content)
        if not any(
            line.lstrip(b"# ").startswith(key + b"=")
            for key in REMOTE_GATES + OPTIONAL_QUALITY_KEYS
        )
    ]


class EnvTemplateSemanticsTests(unittest.TestCase):
    def test_ordered_assignment_records_match_baseline(self):
        records = baseline_records(TEMPLATE.read_bytes())
        digest = hashlib.sha256(b"\n".join(line for _, line in records)).hexdigest()
        self.assertEqual(digest, BASELINE_ASSIGNMENTS_SHA256)

    def test_optional_quality_keys_remain_comment_only_and_default_off(self):
        expected = {
            b"ARTIFICIAL_ANALYSIS_API_KEY": b"# ARTIFICIAL_ANALYSIS_API_KEY=''",
            b"BENCHLM_DATA_KEY": b"# BENCHLM_DATA_KEY=''",
            b"DOTFILES_USE_MODEL_EVIDENCE_RANKING": b"# DOTFILES_USE_MODEL_EVIDENCE_RANKING='0'",
            b"DOTFILES_MODEL_EVIDENCE_MAP": b"# DOTFILES_MODEL_EVIDENCE_MAP=''",
        }
        assignments = [line for _, line in assignment_records(TEMPLATE.read_bytes())]
        for key, prefix in expected.items():
            matching = [
                line
                for line in assignments
                if line.lstrip(b"# ").startswith(key + b"=")
            ]
            self.assertLessEqual(len(matching), 1, key.decode())
            if matching:
                self.assertTrue(matching[0].startswith(prefix), key.decode())

    def test_baseline_detects_status_default_and_order_changes(self):
        original = TEMPLATE.read_bytes()
        mutations = (
            original.replace(b"DO_NOT_TRACK='1'", b"# DO_NOT_TRACK='1'", 1),
            original.replace(b"DO_NOT_TRACK='1'", b"DO_NOT_TRACK='0'", 1),
            original.replace(
                b"DO_NOT_TRACK='1'\nOPENSPEC_TELEMETRY='0'",
                b"OPENSPEC_TELEMETRY='0'\nDO_NOT_TRACK='1'",
                1,
            ),
        )
        for mutated in mutations:
            self.assertNotEqual(mutated, original)
            records = baseline_records(mutated)
            digest = hashlib.sha256(b"\n".join(line for _, line in records)).hexdigest()
            self.assertNotEqual(digest, BASELINE_ASSIGNMENTS_SHA256)

    def test_remote_access_gates_are_comment_only_and_disabled(self):
        lines = TEMPLATE.read_bytes().splitlines()
        seen = set()
        for line in lines:
            for key in REMOTE_GATES:
                if line.lstrip(b"# ").startswith(key + b"="):
                    self.assertNotIn(key, seen, "duplicate remote-access gate")
                    seen.add(key)
                    self.assertTrue(
                        line.startswith(b"# " + key + b"='0'"),
                        f"{key.decode()} must be commented and opt-in",
                    )
        template = TEMPLATE.read_bytes()
        for key in (b"DOTFILES_PASEO_PUBLIC", b"DOTFILES_OPENWEBUI_PUBLIC"):
            # The obsolete names may be mentioned as comments, but cannot
            # appear as assignments that the owner could reactivate.
            self.assertNotRegex(
                template,
                rb"(?m)^\s*(?:#\s*)?(?:export\s+)?" + key + rb"\s*=",
            )
            self.assertIn(b"# " + key + b": retired", template)

    def test_telemetry_defaults_and_litellm_gate_key_order_are_explicit(self):
        records = assignment_records(TEMPLATE.read_bytes())
        by_line = {
            line.split(b"=", 1)[0].lstrip(b"# ").strip(): i
            for i, (_, line) in enumerate(records)
        }
        active = {
            line.split(b"=", 1)[0].strip(): line
            for commented, line in records
            if not commented
        }
        self.assertEqual(active[b"DO_NOT_TRACK"], b"DO_NOT_TRACK='1'")
        self.assertEqual(active[b"OPENSPEC_TELEMETRY"], b"OPENSPEC_TELEMETRY='0'")
        self.assertLess(
            by_line[b"DOTFILES_RUN_LITELLM_SETUP"], by_line[b"LITELLM_MASTER_KEY"]
        )
        self.assertLess(
            by_line[b"LITELLM_MASTER_KEY"], by_line[b"LITELLM_OPENCODE_KEY"]
        )
        self.assertLess(
            by_line[b"LITELLM_OPENCODE_KEY"], by_line[b"LITELLM_COPILOT_CLI_KEY"]
        )
        self.assertLess(
            by_line[b"LITELLM_COPILOT_CLI_KEY"], by_line[b"DOTFILES_RUN_CODEX_SETUP"]
        )
        self.assertLess(
            by_line[b"DOTFILES_RUN_CODEX_SETUP"],
            by_line[b"DOTFILES_CODEX_LITELLM_MODEL"],
        )


if __name__ == "__main__":
    unittest.main()
