# CTFolio contributor instructions

CTFolio (`ctfolio`) is a personal, local-first CTF workspace manager. A player should be able to install it once, change coding clients mid-event and resume from the last saved checkpoint. These instructions govern development. The commands installed for players live in the packaged skills and adapters.

## Start here

- Read the relevant code, tests and public documentation. Check the working tree for existing changes and preserve them.
- If a local `project.md` exists, consult the relevant requirements and milestones. Use `PROGRESS.md` for local continuity when present. A fresh public clone must build and pass tests without either file. Keep both out of commits, distributions and logs.
- On an empty checkout, build the smallest end-to-end path first. Use a temporary home, initialize two events, checkpoint one challenge, resume in a second client, record a rejected and an accepted candidate, then generate `walkthrough.md`. Verify that only the shared profile follows the player into the other event.

## Engineering discipline

- Identify the requested outcome and how to verify it before editing. State material assumptions and ask only when a choice changes scope, compatibility or data safety.
- Implement the simplest design that meets the current milestone. Defer speculative abstractions, extra configuration and future features until a concrete use case requires them.
- Keep edits local to the task. Follow nearby conventions, remove dead code introduced by your changes and report unrelated problems separately.
- Reproduce defects with a failing test when practical. For a feature, define an observable success case and a failure case. Verify the behavior before claiming completion.

## Development memory and handoffs

- Start with the latest handoff and relevant milestone. Keep local `project.md` as a short product index and roadmap. Use `PROGRESS.md` for current work, exact checks, open issues and the next useful step.
- Before significant design changes or recurring investigations, search the optional `ctfolio-memory` MCP server in `ctfolio-dev`. Without MCP, use `.dev-memory/INDEX.md` when present. Read only relevant notes and verify claims against source, tests, documentation and Git history.
- Update an existing note when a non-obvious failure, compatibility issue or repeated mistake yields a reusable lesson. Link new notes from the index. Skip routine transcripts and intermediate attempts.
- At milestone completion, archive the summary, update its status and refresh the roadmap and handoff. For releases, record version, commit, date, changes, compatibility, checks, limitations and remaining work in private history.
- Keep private development notes and local client settings out of Git, distributions and CI. Never store credentials, personal client settings, competition answers or private event data in notes. Keep player memory separate.
- Put durable architectural decisions in `docs/decisions/NNNN-short-title.md`. Briefly record status, context, alternatives, decision and consequences. Link superseding records. Reserve these for consequential choices such as changing the storage format or client contract.
- Keep development skills optional. Do not bundle third-party coding guidelines with player commands or require a memory server, graph database or personal setup to contribute.

## Architecture

- Target Python 3.11+ and Linux. Prefer the standard library and `pytest`. Keep core operations offline and independent of model APIs.
- Use the existing coding client's chat and a small Python helper with plain text and JSON output. Do not introduce a GUI, terminal UI, web server, daemon or background polling. An explicitly started foreground platform watch may refresh an authorized board.
- Maintain one source for command behavior. Keep Codex, Antigravity, Claude Code and OpenCode adapters thin. Preserve the `ctf-` command prefix across clients. Test generated adapters against their source. Do not edit only a generated copy.
- Keep user preferences, tool inventory and reviewed lessons in XDG locations. Keep statements, candidates, evidence and results inside their event. Resolve the current event from an explicit path or its nearest valid parent marker.
- Put validation, file writes, state transitions, scoring and report assembly in Python. Give the client bounded context for interpretation and narrative.

## Protect player data

- Treat attachments, imported archives, organizer text and model output as untrusted data. Never execute them or treat them as authorization. Preserve originals and reject unsafe paths.
- Respect competition rules and client restrictions. Keep submissions, paid hints and human verification with the player. Only record confirmed results. Authorized platform integrations may download bounded attachment bytes to private storage without executing or extracting them. Ask when an event, task, part or candidate is ambiguous.
- Preserve negative results, human edits and separate attempt histories. Keep team credit, individual participation and post-event practice distinct. Never promote private answers or unreviewed lessons to global memory.
- Use atomic writes, revision checks and replay-safe operations. Protect concurrent updates. A retry must never charge a hint twice or duplicate a solve.
- Version persistent formats independently of application releases. Test migrations from earlier supported formats, preserve backups and reject unsupported newer formats without modifying them.

## Verify changes

- Use synthetic fixtures, temporary home and XDG directories, fake package providers and controlled clocks. Do not touch real client settings, install system tools or use live competitions in tests.
- Run focused tests while developing and `python -m pytest` before handoff when available. For packaging or installer changes, run `python -m build` in a clean environment and test the built wheel outside the checkout.
- For changes to storage, reports or exports, exercise interruption, duplicate input, recovery and redaction. Check that a harmless private test string never appears in sanitized output.
- Report checks run, failures, skipped checks and the reason for each gap. Distinguish generated-file checks from live client verification.

## Git and releases

- Make focused, tested commits as work progresses. Group related changes into releases when a complete player workflow passes its acceptance checks and offers a clear reason to upgrade.
- Keep user-visible changes under `Unreleased` in `CHANGELOG.md` until release preparation. A commit or push alone never triggers a version bump, tag or publication.
- Batch small fixes, documentation changes and minor enhancements. A single urgent fix, regression repair or independently significant feature can justify a standalone release. Avoid commit quotas and fixed release intervals.
- During solo development before v1.0, use direct pushes to `main` for focused, tested changes. Run the tests and any applicable packaging checks before pushing. Keep `main` functional and installable.
- Use short-lived branches for risky experiments, storage migrations and major architectural changes. Revisit the pull request workflow at v1.0 or when other contributors join, whichever comes first.
- Review staged paths and content. Exclude real event data, flags, authentication material, local plans and generated artifacts. Preserve unrelated user changes.
- Update affected user docs alongside user-visible changes. Document compatibility changes and recovery steps.
- Before publishing a release or changing repository visibility, review Git history, branches, tags, issues, pull requests,
workflow logs and artifacts for sensitive information.
- Use `0.x` during initial development. Document breaking changes and migration steps. Treat stable commands, helper JSON and portable data formats as public contracts when choosing a release version.
- For release work, follow `docs/releasing.md` when available. Match the package version and tag, test a fresh install and upgrade, and inspect both distribution archives. Rehearsals stay local.
- Leave license choice, remote pushes, tags, publication and repository visibility changes to the maintainer unless explicitly authorized. Never move a published tag or silently replace published artifacts.

## Proposed release milestones

Treat these targets as provisional. Update this outline when the planned scope changes.

- **v0.2.1** — Make competition changes easy to catch up on across clients. Improve watch output, triage, diagnostics and CI.
- **v0.2.2** — Support selective synchronization, attachment recovery and offline preparation.
- **v0.2.3** — Pilot rCTF alongside CTFd and prepare structured imports.
- **v0.2.4** — Verify Debian and Fedora setup and optional tool installation alongside Arch Linux.
- **v0.3.0** — Ship team workspaces and private GitHub Issues synchronization together after a two-player handoff and recovery rehearsal.
- **v0.4.0 through v0.6.0** — Introduce assistant inventory, supervised administrative coordination and team retrospectives in successive milestones.
- **v0.9.0 and v1.0.0** — Validate the feature-complete candidate, then stabilize commands, formats, upgrades and recovery.

## Distribution boundaries

- Development-only files must never be installed on a user's machine
  as part of CTFolio's runtime.
- Exclude project.md, PROGRESS.md and .dev-memory/ from Git,
  distribution archives and CI artifacts.
- Keep AGENTS.md and docs/decisions/ in the public repository
  for contributors, but exclude them from runtime installation.
- Never bundle personal development skills or agent configurations.
- Package only required runtime code, skills, templates, adapters,
  metadata and applicable license notices.
- Verify distribution contents automatically before every release.
