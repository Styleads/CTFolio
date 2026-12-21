# CTfolio

CTfolio is a local-first workspace manager for recording CTF events, picking up work from a saved checkpoint, and assembling a private walkthrough. The Phase 1 preview is an offline Python helper for Linux and Python 3.11+.

## Install the preview

Create a user-owned virtual environment and install a locally built wheel. The helper has no runtime dependencies.

```sh
python -m venv ~/.local/venvs/ctfolio
~/.local/venvs/ctfolio/bin/python -m pip install /path/to/ctfolio-0.1.0-py3-none-any.whl
~/.local/venvs/ctfolio/bin/ctf-agent --version
```

Activate the environment to use the shorter `ctf-agent` command. An installed environment also supports `python -m ctf_agent`. To update, install the replacement wheel in the same environment. To remove it, run that environment's `python -m pip uninstall ctfolio`. Event folders and XDG profile files are independent of the installation.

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

The player supplies the typed import and performs submissions manually. The helper makes no network calls and searches only for an event marker in the current directory or its ancestors. An explicit `--event PATH` selects a workspace for a single invocation.

## Data and recovery

Back up the entire event folder, including its hidden `.ctf/` directory, while helper writes are idle. Back up your CTfolio XDG directories separately. The preview stores source material, notes, exact answers, and feedback as plaintext with private file permissions. Keep the event folder outside shared or version-controlled directories. The walkthrough is a private document and can contain sensitive free text.

If a write is interrupted, rerun the same request with its original request ID and input. If a revision is stale, reload context before writing. If the walkthrough was manually edited, save that copy under another name before regenerating. For an unsupported stored schema, use a compatible CTfolio installation and preserve a backup. [Storage and recovery details](docs/architecture.md)

## Preview scope

Phase 1 supports helper commands in a terminal or shell-capable local session. The client names in the example are labels for attempt ownership. Codex, Antigravity, Claude Code, and OpenCode registration and chat commands are planned for Phase 2. The preview reads a supplied inventory and accepts structured proposals. Live inventory collection, automatic extraction, organizer corrections, attachment tracking, multipart results, scoring, official snapshots, sanitized exports, and migrations come in later phases.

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
