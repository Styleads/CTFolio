# CTfolio

CTfolio is a local-first workspace manager for recording CTF events, picking up work from a saved checkpoint, and assembling a private walkthrough. The preview includes an offline Python helper and local coding-client integrations for Linux and Python 3.11+.

## Install the preview

Install a locally built wheel in an isolated user environment. The helper has no runtime dependencies. If you use pipx, install the wheel and ensure its launcher directory is on your client's PATH.

```sh
pipx install /path/to/ctfolio-0.1.0-py3-none-any.whl
ctf-agent register --client codex --client opencode
ctf-agent register --client codex --client opencode --apply
ctf-agent setup --json
ctf-agent setup --apply
```

A user-owned virtual environment also works. Make its `ctf-agent` launcher available in each client's shell. Register any combination of `codex`, `antigravity`, `claude`, and `opencode`. Later registration reuses the profile. Review the preview before applying it. Start a new client session or reload its commands after registration.

| Client | Start an event |
| --- | --- |
| Codex | Invoke the `ctf-init` skill with `$ctf-init`. |
| Antigravity | Invoke `/ctf-init` from the skill menu. |
| Claude Code | Invoke `/ctf-init`. |
| OpenCode | Invoke `/ctf-init`. |

To update, replace the wheel in the same isolated environment, preview `ctf-agent repair`, and run `ctf-agent repair --apply` to refresh managed adapters. To remove the adapters, preview `ctf-agent uninstall` and run `ctf-agent uninstall --apply`. Then remove the isolated package with `pipx uninstall ctfolio` or that environment's `python -m pip uninstall ctfolio`. Event folders and tool inventories stay on disk.

## Try Paper Trail

From a checkout, copy the absolute path to [the synthetic proposal](tests/fixtures/paper-trail.json). It contains a typed interpretation of a short, uneven event announcement. Create an ordinary empty event folder and run these commands inside it.

```sh
ctf-agent init --json < /path/to/CTFolio/tests/fixtures/paper-trail.json
ctf-agent solve OSINT-001 --json <<'JSON'
{"request_id":"start-1","expected_revision":0,"client":"codex"}
JSON
ctf-agent checkpoint OSINT-001 --json <<'JSON'
{"request_id":"note-1","expected_revision":1,"client":"codex","attempt_id":"A001","kind":"observation","summary":"The organizer specifies label order.","sources":["brief-v1"]}
JSON
```

From a fresh session with access to the event folder, `ctf-agent resume OSINT-001 --json` retrieves the checkpoint. A second client can open its own attempt with `resume OSINT-001 --begin`. Use `candidate` to keep a private answer locally, then `reject` or `accept` after the player confirms the platform's response. Run `ctf-agent finish` for the private walkthrough. [Helper commands and input formats](docs/commands.md)

The player supplies the typed import and performs submissions manually. Event commands run offline and discover the event marker in the current directory or its ancestors. An explicit `--event PATH` selects a workspace for a single invocation.

## Data and recovery

Back up the entire event folder, including its hidden `.ctf/` directory, while helper writes are idle. Back up your CTfolio XDG directories separately. The preview stores source material, notes, exact answers, and feedback as plaintext with private file permissions. Keep the event folder outside shared or version-controlled directories. The walkthrough is a private document and can contain sensitive free text.

If a write is interrupted, rerun the same request with its original request ID and input. If a revision is stale, reload context before writing. If the walkthrough was manually edited, save that copy under another name before regenerating. For an unsupported stored schema, use a compatible CTfolio installation and preserve a backup. [Storage and recovery details](docs/architecture.md)

## Preview scope

The preview accepts structured proposals and organizer updates, preserves registered attachment versions, and discovers a curated set of local tools. Optional package transactions are supported through pacman on Arch-compatible environments and require explicit selections in an interactive terminal. The coding client can prepare a typed proposal from supplied material. The competition workflow includes triage, independent review, multipart results, teammate credit, and supported scoring policies. Finish records the event cutoff and supports separate practice, redacted summaries, and reviewed lessons. Use `ctf-agent export PATH` for a profile or append `--event` for an event. Preview `ctf-agent import PATH` before applying. [Move between machines and recover interrupted transfers](docs/transfers.md). [Setup and diagnostics](docs/commands.md)

All 15 client commands are generated from shared sources. The automated suite checks their files and the Linux helper. Live client discovery depends on each local installation. Event transfers omit prose, files and answers by default. Keep backups for full recovery. [Compatibility](docs/architecture.md) · [Release checks](docs/releasing.md) · [Security](SECURITY.md)

## Develop

Use Linux with Python 3.11 or newer.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest
python -m build
python scripts/check_dist.py dist
```
