"""Require explicit review when the distribution contents change."""

import argparse
import stat
import tarfile
import tomllib
from email.parser import BytesHeaderParser
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

MODULES = {
    "bundles.py", "event_transfer.py", "profile_transfer.py", "providers.py", "ctfd.py", "rctf.py",
    "sync.py", "board_history.py", "board_import.py",
    "__init__.py", "__main__.py", "challenges.py", "cli.py", "events.py",
    "models.py", "paths.py", "reports.py", "storage.py", "doctor.py", "environment.py", "installation.py",
    "attachments.py", "updates.py", "workflow.py", "finish_state.py", "learning.py",
}
SKILLS = {"ctf-sync", "ctf-watch", "ctf-export", "ctf-import", "ctf-init", "ctf-solve", "ctf-resume", "ctf-accept", "ctf-reject", "ctf-finish", "ctf-doctor", "ctf-setup", "ctf-update", "ctf-triage", "ctf-status", "ctf-review", "ctf-learn"}
EGG_INFO = {"PKG-INFO", "SOURCES.txt", "entry_points.txt", "top_level.txt", "dependency_links.txt", "requires.txt"}
DIST_INFO = {"METADATA", "RECORD", "WHEEL", "entry_points.txt", "top_level.txt", "licenses/LICENSE"}


def check(actual, expected, label):
    if len(set(actual)) != len(actual):
        raise SystemExit(f"{label} contains duplicate members")
    if unexpected := set(actual) - expected:
        raise SystemExit(f"{label} contains unexpected members: {sorted(unexpected)}")
    if missing := expected - set(actual):
        raise SystemExit(f"{label} is missing members: {sorted(missing)}")


def check_metadata(raw, version, label):
    metadata = BytesHeaderParser().parsebytes(raw)
    if metadata.get_all("Name") != ["ctfolio"] or metadata.get_all("Version") != [version]:
        raise SystemExit(f"{label} metadata does not match ctfolio {version}")


def verify(directory):
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    version = tomllib.loads(project.read_text())["project"]["version"]
    stem = f"ctfolio-{version}"
    archive, = directory.glob(f"{stem}.tar.gz")
    wheel, = directory.glob(f"{stem}-*.whl")
    with ZipFile(wheel) as package:
        for member in package.infolist():
            if member.is_dir() or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG):
                raise SystemExit("wheel contains nonregular members")
        contents = package.namelist()
        check(contents, {
            *(f"ctf_agent/{name}" for name in MODULES),
            *(f"ctf_agent/resources/skills/{name}.md" for name in SKILLS),
            *(f"{stem}.dist-info/{name}" for name in DIST_INFO),
        }, "wheel")
        check_metadata(package.read(f"{stem}.dist-info/METADATA"), version, "wheel")
    with tarfile.open(archive, "r:gz") as package:
        members = package.getmembers()
        if any(not (member.isdir() or member.isfile()) for member in members):
            raise SystemExit("source distribution contains nonregular members")
        files = []
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or path.parts[0] != stem:
                raise SystemExit("source distribution contains an unsafe path")
            if member.isfile():
                files.append(str(path.relative_to(stem)))
        check(files, {
            "LICENSE", "MANIFEST.in", "PKG-INFO", "README.md", "pyproject.toml", "setup.cfg",
            *(f"src/ctf_agent/{name}" for name in MODULES),
            *(f"src/ctf_agent/resources/skills/{name}.md" for name in SKILLS),
            *(f"src/ctfolio.egg-info/{name}" for name in EGG_INFO),
        }, "source distribution")
        check_metadata(package.extractfile(f"{stem}/PKG-INFO").read(), version, "source distribution")
    print(f"Verified wheel and source distribution for {stem}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    verify(parser.parse_args().directory)
