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

## Continuity across development sessions

- At the end of a milestone, update the maintainer's local `PROGRESS.md` when present. Record completed work, exact checks, open issues and the next useful step. Verify old notes against the current code.
- If repeated mistakes or unresolved questions need more space, use optional private notes in `.dev-memory/`. Link them from a short index and load only relevant entries. Keep them outside Git, packages and CI. Never mix development notes with player memory.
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

- During solo development before v1.0, use direct pushes to `main` for focused, tested changes. Run the tests and any applicable packaging checks before pushing. Keep `main` functional and installable.
- Use short-lived branches for risky experiments, storage migrations and major architectural changes. Revisit the pull request workflow at v1.0 or when other contributors join, whichever comes first.
- Review staged paths and content. Exclude real event data, flags, authentication material, local plans and generated artifacts. Preserve unrelated user changes.
- Update affected user docs and add a concise entry under `Unreleased` in `CHANGELOG.md` for user-visible changes. Document compatibility changes and recovery steps.
- Before publishing a release or changing repository visibility, review Git history, branches, tags, issues, pull requests,
workflow logs and artifacts for sensitive information.
- Use `0.x` during initial development. Document breaking changes and migration steps. Treat stable commands, helper JSON and portable data formats as public contracts when choosing a release version.
- For release work, follow `docs/releasing.md` when available. Match the package version and tag, test a fresh install and upgrade, and inspect both distribution archives. Rehearsals stay local.
- Leave license choice, remote pushes, tags, publication and repository visibility changes to the maintainer unless explicitly authorized. Never move a published tag or silently replace published artifacts.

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
