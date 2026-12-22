# Local release checks

Use a clean Linux environment with Python 3.11 or newer and install the development dependencies from `pyproject.toml`. Run `python -m pytest`, then `python -m build` and `python scripts/check_dist.py dist`. Use an empty output directory for each rehearsal. Review both archives. The manifest check uses a runtime file allowlist, so adding packaged files requires updating the checker deliberately.

Create a fresh virtual environment outside the checkout. Install the built wheel with `python -m pip install --no-deps /absolute/path/to/wheel.whl`. Verify `ctf-agent --version` and run the installed helper tests from an outside directory using the development interpreter.

```sh
CTFOLIO_TEST_LAUNCHER=/absolute/path/to/wheel-env/bin/ctf-agent \
  /absolute/path/to/dev-env/bin/python -m pytest -c /dev/null --rootdir "$PWD" \
  /absolute/path/to/CTFolio/tests/test_workflow.py
```

Repeat the checks with a source tree free of local planning files. An additional artifact check with harmless local-only files present verifies the distribution boundary. For the first preview, test fresh install, reinstall, and an interrupted write against synthetic data. Later releases need an upgrade fixture with the previous supported schema.

Before arranging any publication, review refs and history, issues, pull requests, workflow logs, and release artifacts for private material. Confirm the license and private reporting contact with the maintainer. Match the tested commit, package version, and proposed tag, and describe the tested client combinations and known limitations. Obtain authorization before remote publication, tagging, or a visibility change.

## Transfer and upgrade rehearsal

1. Export a clean tree using `git checkout-index --all --prefix="$TEMP_TREE/"` with an empty absolute destination. Use a second copy containing harmless stand-ins for ignored local notes to exercise the archive allowlist. Never copy real notes into a release tree.
2. Run both supported CI interpreters against the clean tree. Include the hostile transfer, interrupted merge, legacy migration and recovery tests. Install and test the wheel as above. Run `python -m pip install --force-reinstall --no-deps /path/to/wheel.whl` and check the launcher again.
3. In a separate user environment, set HOME and all three XDG roots to fresh temporary directories and unset custom client home overrides. Install the previous wheel, register adapters, edit one generated file, decline an optional package, create two synthetic events, finish one and approve a synthetic lesson. Install the candidate wheel, run `ctf-agent repair`, review the diff, then run `ctf-agent repair --apply`. Verify the two new commands and the preserved edit. Preview and apply adapter uninstall, then uninstall the wheel and compare the event trees, lesson, inventory and database to the saved originals.
4. Keep version and tag unchanged during rehearsal. Describe the tested interpreters, archive checks, live client coverage, migration limits and any outstanding disclosure contact setup in the handoff.
