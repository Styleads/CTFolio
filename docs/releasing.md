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
