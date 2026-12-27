# Optional CTFd integration

Use a CTFd event's HTTPS base URL, including any application subpath. Check the organizer's rules for platform automation, file downloads and AI use before connecting. The helper requires a reviewed `platform_access` rule of `allowed`. If the organizer allows board reads with conditions, record those conditions in the source and use only the permitted refresh and download options.

For explicit `--provider ctfd`, OtterSec rCTF v2 support, `--competition` scoping, and offline local JSON/CSV board imports, see the [platforms guide](platforms.md).

## Start or link an event

In chat, give `ctf-init` the event URL and rules. For the terminal helper, save a proposal in the event directory and pass it on stdin.

```json
{
  "name": "Paper Trail",
  "source": {"label": "Organizer rules", "text": "Participant API reads are allowed."},
  "rules": {"platform_access": "allowed"},
  "challenges": []
}
```

```sh
ctf-agent init --ctfd https://ctf.example.org < proposal.json
ctf-agent sync --status
```

A public board can be fetched without credentials. For a private board, generate a player token in CTFd account settings if the organizer supports it. Save the token as the only line of a regular file accessible only to your user, outside the event and coding-client conversation. Use a local editor and set the file's permissions to `0600`. Add `--token-file /absolute/path/to/ctfd.token` to the init or connect command. CTFolio reads the file independently of the client. Replace its contents locally when rotating a token. If a player token is unavailable or the board refuses API access, use the manual import workflow in CTFolio. [CTFd API access](https://docs.ctfd.io/docs/api/getting-started/)

Pass `--no-files` to init or connect to disable automatic downloads for that connection. Add `--storage-origin https://storage.example.org` only for an organizer-confirmed attachment storage host. Repeat for multiple approved origins.

For an existing event, review a connection with `ctf-agent sync --connect URL`, then add `--apply` to link it. CTFd IDs identify challenges across renames. For a suggested manual association, add `--map ctfd:42=FORENSICS-001` on connect. Different competitions need separate workspaces.

## Refresh during play

In Codex use `$ctf-sync` and `$ctf-watch`. Claude Code, Antigravity and OpenCode use `/ctf-sync` and `/ctf-watch`. The watch skill guides you to a terminal where you can leave the process running. After upgrading, preview `ctf-agent repair`, run `ctf-agent repair --apply` and reload the client.

| Command | Behavior |
| --- | --- |
| `ctf-agent sync` | Preview board changes. |
| `ctf-agent sync --changes` | Read unread board changes and get a token for the displayed history. |
| `ctf-agent sync --ack TOKEN` | Acknowledge that history locally. Changes recorded since it was displayed stay unread. |
| `ctf-agent sync --apply` | Refresh visible challenge names, categories, and point values. |
| `ctf-agent sync ID1 ID2` | Zero-open local preview for selected challenges: shows which tasks will open, file counts, unknown sizes, and verification needs. |
| `ctf-agent sync --category CAT` | Zero-open local preview for challenges in a category (repeatable). Add `--apply` to fetch details and files. |
| `ctf-agent sync --incomplete` | Preview failed, partial, or unreached batch items (never unrelated unopened tasks unless scoped with IDs or `--category`). Add `--apply` to retry. |
| `ctf-agent sync ID --apply` | Open a selected challenge and refresh its statement and files. |
| `ctf-agent sync --full --apply` | Open visible linked challenges and refresh their statements and files. Use `--no-files` to skip downloads on this run. |
| `ctf-agent watch --interval 60` | Run a foreground board refresh until Ctrl+C, disconnect, or cutoff. Use `--json` for line-delimited envelopes. |
| `ctf-agent sync --disconnect --apply` | Remove this workspace's local authorization. Keep its history and the player-managed token file. |

Status and triage refresh a linked board after one minute. Opening or resuming a challenge through its context fetches details at most once every five minutes after success. Use `--offline` on status, triage, context and resume to read cached local records. Use `ctf-agent finish --refresh` to request a final board update while platform access is available.

The foreground watch uses zero model calls and refreshes the board only. The default interval makes about 60 board requests per hour. Choose a longer interval if required by the organizer. Requests back off after transient failures and honor rate limits. CTFd 3.8.9 may record a challenge as opened when its detail endpoint is called, including selected detail previews and a full refresh. [CTFd challenge endpoint](https://github.com/CTFd/CTFd/blob/3.8.9/CTFd/api/v1/challenges.py)

Status and triage show an unread count and preview. Run `sync --changes` for the full history. The history includes separate disappearance and return entries even when both occur between views. Watch and ordinary reads leave acknowledgment to the player. Eligible unopened challenges appear in triage with a selected detail command.

Run `ctf-agent doctor --event PATH --json` for offline diagnostics, including board and detail timestamps, retry times and attachment completion. If files are missing, refresh the selected challenge or register them manually.

Locked previews are counted and skipped. A previously visible challenge can become unavailable. CTFolio keeps its local records and reuses the challenge ID when it returns. An empty board can indicate a competition has yet to open. On later empty responses, CTFolio preserves existing challenge availability. For an organizer change that conflicts with a local edit, use `sync ID --apply --resolve keep-local` or `--resolve use-remote` after reviewing the affected fields.

## Files and compatibility

Supported attachments download when challenge details open, with a 64 MiB limit per file and a 256 MiB limit for a batch or full refresh. Transfer budgets are enforced even across failed, truncated, timed-out, or oversized streams. Registered originals are stored privately in `.ctf/attachments/` under their SHA-256 digest. A sync result gives the relative path. Verified local copies reuse cached HTTP validators (`ETag` / `Last-Modified`) when the origin and path match (ignoring ephemeral query strings and signed tokens); a `304 Not Modified` response reuses local bytes with zero budget cost and no duplicate version. If the server does not supply validators, verification requires a download and the preview/result discloses it. A different digest creates a new version, preserves earlier bytes, and marks only the affected challenge stale. Treat the contents as untrusted and inspect them only in a suitable isolated environment. For unsupported file locations, conflicting filenames or oversized files, use the event browser and the existing manual registration flow. Signed URLs stay in memory during retrieval and are never stored in `event.json` or `ctfd-cache.json`. [CTFd file delivery](https://github.com/CTFd/CTFd/blob/3.8.9/CTFd/views.py#L393)

CTFolio 0.2.0 was tested with synthetic public and private boards on CTFd 3.8.9 over HTTPS. Custom challenge plugins, SSO, disabled player tokens, and deployments that change the API response can require the manual workflow. Result confirmations and the local scoring policy remain player-controlled.

Linked events use schema 3. Linking an older event saves a private copy of its prior marker. Before upgrading, back up the complete workspace. To roll back to v0.1.1, restore a matching pre-link workspace backup. To carry later work forward locally, export a bundle and import it using a compatible helper. Connection permissions and credentials are local to the original workspace. A restored event must be explicitly linked again.
