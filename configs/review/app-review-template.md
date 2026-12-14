# Woofbot review body template

Use this structure for the review body submitted through `.github/workflows/app-review.yml`. The workflow injects the marker, the decision header, the reviewer identity, the authenticated dispatcher, the run link and the reviewed head. Do not repeat those in the body.

The body must contain these headings:

- `## Scope and head`
- `## Verified`
- `## Limits`

These sections are recommended:

- `## Blocking findings`
- `## Advisory findings`
- `## Follow-ups`
- `## Attribution`

## Scope and head

State the pull request, the exact head, what you read (diff, files, tests, issues) and what you did not read. Keep it short.

## Verified

List the decisive commands, exit codes and observed evidence. Use `CI-verified`, `host-qualified`, `unverified` and `not run` accurately. Do not claim a host or client result you did not observe.

## Blocking findings

Number each finding. Include `file:line`, the observed defect, the evidence, and the smallest correct fix. If there are none, say `None.`

## Advisory findings

Number each non-blocking finding with the same evidence and fix. Keep style preferences out unless the repository standard makes them actionable.

## Follow-ups

List non-blocking obligations that must exist after merge, with an owner or a linked issue where possible.

## Limits

State what was not run, what the evidence does not prove, and any unresolved ambiguity. This section is mandatory.

## Attribution

Name the reviewer, the model source (or `unverified`) and any other material contributors. The workflow also records the authenticated dispatcher; do not attribute a review to a person or agent who did not contribute.

## Inline and file-level observations

Changed-line comments belong in the workflow's `comments_json` input, one object per finding:

```json
[
  {
    "path": "docs/example.md",
    "line": 42,
    "side": "RIGHT",
    "start_line": 40,
    "body": "**MAJOR** ... Evidence ... Fix ..."
  }
]
```

Put observations on unchanged files in this review body. The workflow validates every inline anchor against the exact PR diff; an unchanged path, line or cross-hunk range fails before posting. File-level comments and thread replies are not enabled until the sandbox verifies the GitHub API path.
