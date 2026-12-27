#!/usr/bin/env bash
set -euo pipefail

# Submit a Woofbot App review for an exact pull-request head.
#
# This is a local convenience wrapper around `gh workflow run app-review.yml`.
# The workflow itself performs the authoritative validation and posting.

usage() {
  cat <<'USAGE'
Usage: scripts/submit-app-review.sh --pr NUMBER --event EVENT \
  --reviewer-name NAME --reviewer-model MODEL --head-sha SHA \
  --body-file PATH [--comments-file PATH] [--reviewer-model-source TEXT] \
  [--changed-files-file PATH] [--idempotency-key KEY] \
  [--supersede-review-ids JSON] [--supersede-reason TEXT] [--dry-run]

Events: COMMENT, REQUEST_CHANGES, APPROVE.

The body file must use configs/review/app-review-template.md. Changed-line
comments are a JSON array in --comments-file. For APPROVE, changed files are
fetched from the PR when --changed-files-file is omitted.
--supersede-review-ids is an optional JSON array of every active same-signer
Woofbot blocker; --supersede-reason is the owner's concrete repair reason.
Both are valid only with APPROVE and must be supplied together.
USAGE
}

die() {
  echo "submit-app-review: $*" >&2
  exit 2
}

fail() {
  echo "submit-app-review: $*" >&2
  exit 1
}

need_value() {
  if [[ $# -lt 2 || -z "${2:-}" ]]; then
    die "$1 requires a value"
  fi
}

pr=""
event=""
reviewer_name=""
reviewer_model=""
reviewer_model_source=""
head_sha=""
body_file=""
comments_file=""
changed_files_file=""
idempotency_key=""
supersede_review_ids=""
supersede_reason=""
dry_run=0

while [[ $# -gt 0 ]]; do
  case "$1" in
  --help | -h)
    usage
    exit 0
    ;;
  --pr)
    need_value "$@"
    pr="$2"
    shift 2
    ;;
  --event)
    need_value "$@"
    event="$2"
    shift 2
    ;;
  --reviewer-name)
    need_value "$@"
    reviewer_name="$2"
    shift 2
    ;;
  --reviewer-model)
    need_value "$@"
    reviewer_model="$2"
    shift 2
    ;;
  --reviewer-model-source)
    need_value "$@"
    reviewer_model_source="$2"
    shift 2
    ;;
  --head-sha)
    need_value "$@"
    head_sha="$2"
    shift 2
    ;;
  --body-file)
    need_value "$@"
    body_file="$2"
    shift 2
    ;;
  --comments-file)
    need_value "$@"
    comments_file="$2"
    shift 2
    ;;
  --changed-files-file)
    need_value "$@"
    changed_files_file="$2"
    shift 2
    ;;
  --idempotency-key)
    need_value "$@"
    idempotency_key="$2"
    shift 2
    ;;
  --supersede-review-ids)
    need_value "$@"
    supersede_review_ids="$2"
    shift 2
    ;;
  --supersede-reason)
    need_value "$@"
    supersede_reason="$2"
    shift 2
    ;;
  --dry-run)
    dry_run=1
    shift
    ;;
  *)
    die "unknown argument: $1"
    ;;
  esac
done

[[ "$pr" =~ ^[1-9][0-9]*$ ]] || die "--pr must be a positive integer"
case "$event" in
COMMENT | REQUEST_CHANGES | APPROVE) ;;
*) die "--event must be COMMENT, REQUEST_CHANGES or APPROVE" ;;
esac
[[ -n "$reviewer_name" ]] || die "--reviewer-name is required"
[[ -n "$reviewer_model" ]] || die "--reviewer-model is required"
[[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || die "--head-sha must be 40 lowercase hex characters"
if [[ -n "$supersede_review_ids" || -n "$supersede_reason" ]]; then
  [[ "$event" == "APPROVE" ]] || die "--supersede-* flags are valid only with APPROVE"
  [[ -n "$supersede_review_ids" && -n "$supersede_reason" ]] || die "--supersede-review-ids and --supersede-reason must be supplied together"
fi
[[ -f "$body_file" ]] || die "--body-file must exist"
[[ -z "$comments_file" || -f "$comments_file" ]] || die "--comments-file must exist"
[[ -z "$changed_files_file" || -f "$changed_files_file" ]] || die "--changed-files-file must exist"

repo="$(gh repo view --json nameWithOwner --jq '.nameWithOwner')"
current_head="$(gh api "repos/${repo}/pulls/${pr}" --jq '.head.sha')"
[[ "$current_head" == "$head_sha" ]] || die "stale head: requested ${head_sha}, current ${current_head}"

changed_files_source=""
if [[ "$event" == "APPROVE" && -z "$changed_files_file" ]]; then
  if ! changed_files_text="$(gh api --paginate "repos/${repo}/pulls/${pr}/files?per_page=100" \
    --jq '.[] | .filename, (.previous_filename // empty)')"; then
    fail "failed to fetch changed files"
  fi
  exec 8<<<"$changed_files_text"
  changed_files_source="/dev/fd/8"
fi

comments_json="[]"
if [[ -n "$comments_file" ]]; then
  comments_json="$(cat "$comments_file")"
fi
body="$(cat "$body_file")"

diff_source=""
if [[ "$comments_json" != "[]" ]]; then
  if ! diff_text="$(gh pr diff "$pr" --repo "$repo")"; then
    fail "failed to fetch PR diff"
  fi
  exec 9<<<"$diff_text"
  diff_source="/dev/fd/9"
fi

args=(
  --pr-number "$pr"
  --event "$event"
  --reviewer-name "$reviewer_name"
  --reviewer-model "$reviewer_model"
  --head-sha "$head_sha"
  --body-file "$body_file"
  --comments-json "$comments_json"
  --check
)
[[ -z "$reviewer_model_source" ]] || args+=(--reviewer-model-source "$reviewer_model_source")
[[ -z "$idempotency_key" ]] || args+=(--idempotency-key "$idempotency_key")
[[ -z "$changed_files_file" ]] || args+=(--changed-files-file "$changed_files_file")
[[ -z "$changed_files_source" ]] || args+=(--changed-files-file "$changed_files_source")
[[ -z "$diff_source" ]] || args+=(--diff-file "$diff_source")

python3 scripts/app-review-payload.py "${args[@]}"

if [[ "$dry_run" -eq 1 ]]; then
  echo "would run: gh workflow run app-review.yml"
  echo "  pr_number=${pr} event=${event} reviewer=${reviewer_name} head=${head_sha}"
  if [[ -n "$supersede_review_ids" ]]; then
    echo "  supersede_review_ids=${supersede_review_ids} supersede_reason=<provided>"
  fi
  exit 0
fi

dispatch=(
  workflow run app-review.yml
  -f "pr_number=${pr}"
  -f "event=${event}"
  -f "reviewer_name=${reviewer_name}"
  -f "reviewer_model=${reviewer_model}"
  -f "head_sha=${head_sha}"
  -f "body=${body}"
  -f "comments_json=${comments_json}"
)
[[ -z "$reviewer_model_source" ]] || dispatch+=(-f "reviewer_model_source=${reviewer_model_source}")
[[ -z "$idempotency_key" ]] || dispatch+=(-f "idempotency_key=${idempotency_key}")
[[ -z "$supersede_review_ids" ]] || dispatch+=(-f "supersede_review_ids=${supersede_review_ids}")
[[ -z "$supersede_reason" ]] || dispatch+=(-f "supersede_reason=${supersede_reason}")

gh "${dispatch[@]}"
echo "dispatched Woofbot review for #${pr} at ${head_sha} (${event})"
