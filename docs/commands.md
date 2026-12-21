# Phase 1 helper reference

Run `ctf-agent --help` for the implemented commands. Add `--json` for a stable envelope, or omit it for plain text. The helper accepts `--event PATH` before or after the subcommand. An explicit path names the root itself. With no explicit path, discovery walks upward from the current directory. A corrupt or unsupported nearer marker blocks discovery into an outer event.

Successful operations exit with code 0. Failed operations exit with code 1 and an error object with `code` and `message`. JSON mode writes one object to stdout.

```json
{"ok":true,"schema_version":1,"data":{"challenge_id":"OSINT-001","revision":1,"attempt_id":"A001"},"warnings":[],"error":null}
```

Common error codes include `missing_context`, `unknown_challenge`, `ambiguous_challenge`, `stale_revision`, `request_conflict`, `action_denied`, `unsafe_path`, `corrupt_data`, `unsupported_schema`, and `access_denied`. Warnings are objects with `code` and `message`.

## Read and initialize

| Operation | Input and result |
| --- | --- |
| `profile` | Show the XDG config, data, and state roots and the supplied tool inventory. |
| `init` | Read a typed event proposal from stdin. Write the initial event marker in the current or explicit folder. The same normalized proposal can be replayed. |
| `context ID` or `resume ID` | Show the event rules, statement, challenge revision, last committed checkpoint, current attempt, and up to the ten most recently added candidate IDs with states. Include profile inventory when readable. |
| `finish` | Build or refresh `walkthrough.md` with one section per challenge. Requires `private_reporting` to be explicitly `allowed`. |

The event proposal requires `name`, `source` with `label` and exact `text`, and an array of 1–100 `challenges`. Each challenge requires a unique `id` such as `OSINT-001`, `title`, `category`, and `statement`. Nonnegative integer `points` are optional and remain null when unknown. An optional `timezone` uses an IANA identifier. An optional `rules` object accepts `ai_assistance` and `private_reporting` with `allowed`, `prohibited`, `conditional`, or `unknown`. Omitted rule states become `unknown`. Supply valid UTF-8 JSON through stdin. Unknown fields fail validation. [Paper Trail sample input](../tests/fixtures/paper-trail.json)

The profile reads `${XDG_STATE_HOME:-$HOME/.local/state}/ctf-agent/tools.json`. A minimal record is `{"schema_version":1,"tools":[{"tool_id":"document-reader","status":"available"}]}`. Supported statuses are `available`, `unavailable`, and `inaccessible`. Missing or unreadable inventory produces a warning and a null value. The helper never collects or updates inventory in this preview.

## Change a challenge

All challenge writes take a JSON object on stdin. Include a unique `request_id` for the challenge, the `expected_revision` from context (or the previous successful write), and a short lowercase `client` label. A fresh challenge starts at revision 0. Each committed change increments that revision. An exact replay with the same request ID returns the original response, including its revision. To recover from a stale revision, reload context and choose a new request ID for the revised action.

| Operation | Additional input |
| --- | --- |
| `solve ID` or `resume ID --begin` | Opens an attempt and returns its `attempt_id`. A different client can take over explicitly using the current revision. |
| `checkpoint ID` | Active `attempt_id`, `kind` (`observation`, `failed_approach`, `blocker`, or `next_step`), `summary`, and optional `sources`. |
| `candidate ID` | Active `attempt_id` and exact `value`. Returns the candidate ID and its pending state. |
| `reject ID` or `accept ID` | Active `attempt_id`, explicit `candidate_id`, `confirmed` set to true by the player, and `feedback`. |

After the README example, open a second attempt at revision 2.

```sh
ctf-agent resume OSINT-001 --begin --json <<'JSON'
{"request_id":"handoff-1","expected_revision":2,"client":"opencode"}
JSON
ctf-agent candidate OSINT-001 --json <<'JSON'
{"request_id":"candidate-1","expected_revision":3,"client":"opencode","attempt_id":"A002","value":"demo{sample}"}
JSON
```

After the player has manually checked the answer with the organizer, record their confirmation.

```sh
ctf-agent accept OSINT-001 --json <<'JSON'
{"request_id":"outcome-1","expected_revision":4,"client":"opencode","attempt_id":"A002","candidate_id":"C1","confirmed":true,"feedback":"The organizer accepted this answer."}
JSON
ctf-agent finish --json
```

The rejection request uses the same shape and records a distinct outcome. A rejected exact value cannot be registered as a fresh candidate. The preview supports one required part, P1. Keep exact values out of shell arguments and checkpoints. For real material, use a private input file or a client's stdin handling to avoid interactive shell history.
