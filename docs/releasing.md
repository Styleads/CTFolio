# Releasing CTFolio

## Version and compatibility

Use the version in `pyproject.toml` for both distributions. The corresponding Git tag adds a leading `v`, so version `0.1.0` uses `v0.1.0`. Mark previews as pre-releases.

Move the relevant changelog entries under a dated version heading and keep an empty `Unreleased` section. Document changes to commands, helper JSON, stored data and transfers. Include migration and rollback steps when compatibility changes.

## Build and test

Start from a clean checkout of the candidate commit on Linux with Python 3.11 or newer. Run the test suite on both Python versions in [CI](../.github/workflows/tests.yml). The following commands build into a fresh directory outside the checkout.

```sh
repo=$(git rev-parse --show-toplevel)
cd "$repo"
work=$(mktemp -d)
python3 -m venv "$work/dev"
dev="$work/dev/bin/python"
"$dev" -m pip install 'pytest>=8' 'build>=1.2'
"$dev" -m pytest
"$dev" -m build --outdir "$work/dist"
"$dev" scripts/check_dist.py "$work/dist"
```

Inspect the wheel and source archive. The [distribution checker](../scripts/check_dist.py) verifies package metadata and required files against an allowlist. Review any allowlist change alongside the reason the new files are needed.

```sh
"$dev" -m zipfile -l "$work"/dist/*.whl
tar -tzf "$work"/dist/*.tar.gz
(cd "$work/dist" && sha256sum *.whl *.tar.gz)
```

## Verify the installed package

Use the same shell. Run the workflow suite outside the checkout with the installed launcher. Confirm the reported version before and after reinstalling.

```sh
(
  set -eu
  cd "$work"
  export HOME="$work/home" XDG_CONFIG_HOME="$work/config"
  export XDG_DATA_HOME="$work/data" XDG_STATE_HOME="$work/state"
  unset CODEX_HOME CLAUDE_CONFIG_DIR OPENCODE_CONFIG_DIR PYTHONPATH
  mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME"
  "$dev" -m venv wheel
  wheel/bin/python -m pip install --no-index --no-deps dist/*.whl
  wheel/bin/ctf-agent --version
  CTFOLIO_TEST_LAUNCHER="$work/wheel/bin/ctf-agent" \
    "$dev" -m pytest -c /dev/null --rootdir "$work" "$repo/tests/test_workflow.py"
  wheel/bin/python -m pip install --no-index --no-deps --force-reinstall dist/*.whl
  wheel/bin/ctf-agent --version
)
```

## Upgrade and release checks

- Test upgrades from the previous supported version using a synthetic profile and two events. Verify recovery after interrupted writes, replayed requests and transfers. For the first release, use a fresh install and reinstall.
- Check adapter repair and removal with a manually edited command. Confirm that the edit, inventory, approved lessons and event records survive.
- Record which clients discovered commands in live sessions and which had generated files checked only.
- Tag the exact commit that passed CI. Attach the inspected wheel and source distribution, then verify the downloaded checksums and installation. Publish fixes under a new version and leave existing tags and assets intact.

For releases with CTFd support, use the offline CTFd fixtures in CI and rehearse with a synthetic CTFd 3.8.9 instance when available. Check player-token access, lazy details, downloads, watch interruption, disconnected transfers and rollback from a full workspace backup. Record which deployment configurations were tested.
