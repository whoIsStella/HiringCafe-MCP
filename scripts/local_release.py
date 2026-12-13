"""Install a locked local build or switch back to the previously verified environment."""

import argparse
import fcntl
import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT = Path.home() / ".local" / "share" / "hiringcafe-mcp"


def target(root, name):
    link = root / name
    if not link.is_symlink():
        if link.exists():
            raise SystemExit(f"Refusing to replace a non-symlink at {link}")
        return None
    release = link.resolve(strict=True)
    if release.parent != root or not release.name.startswith("build-"):
        raise SystemExit(f"Unexpected release link at {link}")
    return release


def switch(root, name, release):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        link = Path(tmp) / name
        link.symlink_to(release.name, target_is_directory=True)
        os.replace(link, root / name)


def check(path, version=None):
    args = [
        path / "bin/python",
        REPO / "scripts/smoke_stdio.py",
        "--executable",
        path / "bin/hiringcafe-mcp",
    ]
    if version:
        args.extend(["--expect-version", version])
    subprocess.run(args, check=True, timeout=45)


def install(root, source):
    version = tomllib.loads((source / "pyproject.toml").read_text())["project"]["version"]
    release = Path(tempfile.mkdtemp(dir=root, prefix="build-"))
    try:
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(release)}
        subprocess.run(
            ["uv", "sync", "--locked", "--no-dev", "--no-editable"],
            cwd=source,
            env=env,
            check=True,
            timeout=300,
        )
        subprocess.run(
            ["uv", "pip", "check", "--python", release / "bin/python"],
            env=env,
            check=True,
            timeout=45,
        )
        check(release, version)
    except BaseException:
        shutil.rmtree(release)
        raise
    return release


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "rollback", "check"])
    parser.add_argument("--root", type=Path, default=DEFAULT)
    parser.add_argument(
        "--source", type=Path, default=REPO, help="Trusted local checkout to install"
    )
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (root / ".release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = target(root, "current")
        previous = target(root, "previous")
        if args.action == "check":
            if current is None:
                raise SystemExit("No installed release")
            check(current)
            return
        if args.action == "rollback":
            if previous is None or previous == current:
                raise SystemExit("No previous release to restore")
            check(previous)
            candidate = previous
        else:
            candidate = install(root, args.source.resolve())
        if current:
            switch(root, "previous", current)
        switch(root, "current", candidate)
        print(f"Ready for the next client launch at {root}/current/bin/hiringcafe-mcp")


if __name__ == "__main__":
    try:
        main()
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
        raise SystemExit(
            f"Local release failed ({type(exc).__name__}). Check the current build before retrying."
        ) from None
