# CTFolio

CTFolio is a local-first workspace manager for capture the flag competitions. Save a checkpoint in Codex, open the same folder in OpenCode, and pick up where you left off. When the event ends, generate a private Markdown walkthrough from your notes and confirmed results.

[Install](#install) · [First event](#your-first-event) · [Commands](#client-commands) · [Privacy](#privacy-and-portability) · [Troubleshooting](#backup-and-recovery)

## Install

**Requirements** · Linux and Python 3.11 or newer. The helper uses only the Python standard library. Arch Linux is optional. Only the built-in installer for additional tools requires `pacman`.

### 1. Install the helper

Download [the 0.2.3 wheel](https://github.com/Styleads/CTFolio/releases/download/v0.2.3/ctfolio-0.2.3-py3-none-any.whl) from [GitHub Releases](https://github.com/Styleads/CTFolio/releases). In the download directory, install it with [pipx](https://pipx.pypa.io/).

```sh
pipx install ./ctfolio-0.2.3-py3-none-any.whl
pipx ensurepath
```

Restart your terminal and run `ctf-agent --version`. The package is named `ctfolio` and the executable is `ctf-agent`.

<details>
<summary>Install without pipx</summary>

Use a dedicated Python environment and link its launcher into your user bin directory.

```sh
python3 -m venv "$HOME/.local/share/ctfolio-venv"
"$HOME/.local/share/ctfolio-venv/bin/python" -m pip install --no-index ./ctfolio-0.2.3-py3-none-any.whl
mkdir -p "$HOME/.local/bin"
ln -s "$HOME/.local/share/ctfolio-venv/bin/ctf-agent" "$HOME/.local/bin/ctf-agent"
export PATH="$HOME/.local/bin:$PATH"
ctf-agent --version
```

Keep `~/.local/bin` on the PATH used by your shell and coding client. If a launcher already exists, check `command -v ctf-agent` before replacing it.

</details>

<details>
<summary>Install from a source checkout</summary>

```sh
git clone https://github.com/Styleads/CTFolio.git
cd CTFolio
pipx install .
pipx ensurepath
```

Restart your terminal and run `ctf-agent --version`. This installs the checked-out revision. See [Contributing](#contributing) for an editable installation.

</details>

### 2. Register your client

Choose a client from the table. In your terminal, preview the changes, then repeat with `--apply` to install the commands.

```sh
ctf-agent register --client codex
ctf-agent register --client codex --apply
```

| Client | Registration option | First run in chat | Resume a challenge |
| --- | --- | --- | --- |
| Codex | `--client codex` | `$ctf-setup` | `$ctf-resume OSINT-001` |
| Claude Code | `--client claude` | `/ctf-setup` | `/ctf-resume OSINT-001` |
| OpenCode | `--client opencode` | `/ctf-setup` | `/ctf-resume OSINT-001` |
| Antigravity | `--client antigravity` | `/ctf-setup` in the skill menu | `/ctf-resume OSINT-001` |

Repeat `--client` to select multiple clients, or register more later. Codex and Antigravity share skill files. Registration preserves existing files that conflict with a command.

### 3. Run setup once

Start a fresh client session. Run **`/ctf-setup`** or **`$ctf-setup` in Codex**. Review the detected tools and ask the client to save the inventory. All events in that environment share it. You can skip setup and work without an inventory.

Using the terminal only? Skip registration, run `ctf-agent setup` to preview and `ctf-agent setup --apply` to save. Neither command installs system packages. [Try the terminal walkthrough](docs/commands.md#paper-trail-terminal-walkthrough).

## Your first event

Check the organizer's AI and data-sharing rules before opening event material in a coding client. The helper works offline, but your client may send context to a provider.

Create a private event folder and open it in your client. No Git repository is required.

```sh
mkdir -p "$HOME/ctfs"
mkdir -m 700 "$HOME/ctfs/paper-trail"
cd "$HOME/ctfs/paper-trail"
```

Try these three messages in chat. In Codex, replace the leading `/` with `$`.

```text
/ctf-init Paper Trail. AI assistance and private reporting are allowed. OSINT-001, Where was this? Read the demo map label. 100 points.

/ctf-solve OSINT-001 Save this observation from brief-v1. The organizer specifies label order.

/ctf-status
```

Open the same folder in a new session and run `/ctf-resume OSINT-001`. You should see the observation about label order. Ask the new client to take over when you're ready. The earlier attempt stays in the event history.

You submit answers and buy hints yourself. After checking a submission, use `/ctf-reject` or `/ctf-accept` with the challenge and candidate ID to record the result.

**Use `/ctf-finish --draft` while competing.** Running `/ctf-finish` records the live cutoff and writes `walkthrough.md`, including unfinished challenges. Later practice stays separate. Private reporting must be explicitly allowed.

## Optional platform integrations and local imports

Link an authorized **CTFd** or **OtterSec rCTF v2** board during event initialization or connect an existing workspace, or import local JSON/CSV board snapshots offline for custom hosts. CTFolio discovers newly released challenges and fetches statements and supported attachments when you open a task. Run `ctf-agent watch` in a terminal for continuous board refresh with zero model calls. Live upstream rCTF instances remain untested (validated with synthetic fixtures only). See the [platforms guide](docs/platforms.md) and [CTFd setup guide](docs/ctfd.md).

## Client commands

Prefix commands with `/` in Claude Code, OpenCode, and Antigravity, or `$` in Codex. Commands are listed in typical workflow order.

| Command | Usage / key options | What it does |
| --- | --- | --- |
| `ctf-setup` | `--refresh`; optional package choices | Inspect tools, save the shared inventory on request, and preview optional packages. |
| `ctf-init` | Paste rules, scoring, tasks, or notes | Create a new event in the current folder from a reviewed typed proposal. |
| `ctf-triage` | — | Rank actionable challenges and explain blockers, inputs, and rules. |
| `ctf-solve` | `ID` (or title/alias) | Start an attempt, save checkpoints and candidates, and record blockers. |
| `ctf-resume` | `ID` (`--brief`, `--practice`, or take over) | Reload the last checkpoint, start a handoff or separate practice, or print a safe brief. |
| `ctf-review` | `ID` (`--practice`) | Assess primary evidence first, then compare with prior notes and record disagreements. |
| `ctf-accept` | `ID` (confirm candidate, part, or credit in chat) | Record a player-confirmed acceptance, including multi-part and teammate credit. |
| `ctf-reject` | `ID` (confirm candidate or part in chat) | Record a player-confirmed rejection and block repeating the exact string. |
| `ctf-update` | Paste announcement, hint, or file note | Preview and apply organizer changes, attachment versions, and confirmed hint costs. |
| `ctf-status` | — | Summarize time left, outcomes, pending confirmations, blockers, and official vs. local score. |
| `ctf-finish` | `--draft`, `--redacted`, `--include-answers` | Audit tasks, record the live cutoff, and build `walkthrough.md` or a count-only summary. |
| `ctf-sync` | Preview or refresh CTFd | Link a board, synchronize organizer material and review unread changes. |
| `ctf-watch` | Optional interval | Start a foreground board watch from a terminal. |
| `ctf-learn` | Review proposals or search saved lessons | Approve, edit, merge, or reject reusable lessons after finishing; search approved lessons. |
| `ctf-export` | `PATH` (`--event`, `--include-flags`, `--include-files`, `--include-text`) | Preview or export a portable profile or selected event transfer bundle. |
| `ctf-import` | `PATH` (`--into DIR`, `--trust-lessons`) | Validate, preview, and restore a profile or event bundle safely. |
| `ctf-doctor` | `--event PATH` (optional) | Read-only check for adapter, inventory, event and platform synchronization problems. |

For every chat command, `ctf-agent` subcommand, flag, and JSON stdin schema, see the [command reference](docs/commands.md). Use `ctf-agent --help` in the terminal for live usage text. Add `--json` for machine-readable output.

### Using companion skills

CTFolio works on its own. If you install a specialist skill separately, select it yourself in your client. CTFolio does not launch other skills, delegate work or monitor the conversation.

For example, start the Paper Trail challenge with `$ctf-solve OSINT-001` in Codex. After consulting a companion, send a message like this in the same chat.

> Save a checkpoint for OSINT-001. I checked brief-v1 and found a reference to a map, but no label. Record this as a failed approach.

Open the same event folder in another client and run `/ctf-resume OSINT-001`. The saved checkpoint travels with the event. Unsaved chat and installed skills stay with the original client environment. See the [handoff example](docs/commands.md#companion-skill-handoff).

Check the event rules before sharing material with any skill. Keep submissions, verification and purchases in your hands. Review companion drafts separately before including text in a private writeup.

## Privacy and portability

| Location | What stays there |
| --- | --- |
| Event folder | Organizer material, originals under `.ctf/`, attempts, exact answers in `challenges/ID/flags.json`, feedback and reports |
| User profile | Tool inventory, registration records, preferences, aggregate results and approved lessons. Run `ctf-agent profile` for your XDG paths. |
| Profile transfer | Preferences, reviewed lessons, event identifiers and aggregate history. Imported lessons await review by default. |
| Event transfer | Structured progress with placeholder text. Answers, original files and private prose require explicit selections. |

**Treat events, reports and bundles as private plaintext.** Free text can contain secrets even when answer fields are omitted. `finish --redacted` generates a separate count-only summary for eligible challenges. Check warnings and review the file before sharing. No command publishes it.

Use `ctf-agent export ~/player.ctfolio` to preview a profile or `ctf-agent export ~/paper.ctfolio --event` from an event folder. Repeat with `--apply` to write a new file. See [transfer options and restore instructions](docs/transfers.md).

## Backup and recovery

Stop writes and back up the complete event, including hidden files, and the XDG profile separately. A transfer omits history needed for a full rollback.

| Symptom | Action |
| --- | --- |
| Client cannot find a command | Check `command -v ctf-agent` in its shell, run `ctf-agent doctor`, review `ctf-agent repair` and reload the client. |
| Missing event | Open the event root or a subfolder, or pass `--event /path/to/event`. The nearest marker determines the event. |
| Interrupted write or stale revision | Retry the identical request with its original ID. For a stale revision, reload context and use a new ID for the revised request. |
| Edited report or interrupted finish | Move the edited copy to a safe location before rebuilding. Rerun finish to resume or retry profile sync. |
| Unsupported schema or damaged records | Preserve the originals. Use a compatible helper or restore a matching backup. [Storage and recovery](docs/architecture.md) |

## Update or uninstall

Before linking an event to CTFd, save a full workspace backup. Linking upgrades the event marker to schema 3. Restoring a pre-link backup lets you return to v0.1.1. [Compatibility and rollback](docs/ctfd.md#files-and-compatibility)

With pipx, run `pipx install --force ./ctfolio-0.2.3-py3-none-any.whl` using the downloaded filename, or `pipx install --force .` from an updated checkout. With the virtual environment above, run `"$HOME/.local/share/ctfolio-venv/bin/python" -m pip install --upgrade ./ctfolio-0.2.3-py3-none-any.whl`.

Preview `ctf-agent repair`, then run `ctf-agent repair --apply` and reload the client. Check `ctf-agent doctor` in each event before resuming.

To remove integrations, preview `ctf-agent uninstall` and run `ctf-agent uninstall --apply` **before** removing the package. Edited adapters stay in place. Run `pipx uninstall ctfolio` or `"$HOME/.local/share/ctfolio-venv/bin/python" -m pip uninstall ctfolio`. For the latter, remove the launcher symlink you created in `~/.local/bin`. Event folders and profile data remain on disk.

## Platform support and limitations

- Linux is the supported platform. CI runs on Ubuntu with Python 3.11 and 3.14. Native Windows lacks the required Unix file locks. macOS is untested.
- Tests check generated files for all four clients. Codex and OpenCode discovered all 17 commands in isolated profiles. Live discovery in Claude Code and Antigravity remains unverified.
- On Linux systems without pacman, install optional tools with your usual package manager and refresh the [tool inventory](docs/commands.md#inventory-and-package-choices) with `ctf-agent setup --refresh --apply`.
- Reminders measure inactivity when context is read. Custom scoring can leave the local estimate incomplete. Only player-supplied observations count as official scores.

## Contributing

Use synthetic data and keep real workspaces outside the repository. From a checkout, run the following in a fresh environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest
python -m build
python scripts/check_dist.py dist
```

[Contributor instructions](AGENTS.md) · [Release procedure](docs/releasing.md) · [Changelog](CHANGELOG.md) · [Report a vulnerability privately](SECURITY.md) · [MIT license](LICENSE)
