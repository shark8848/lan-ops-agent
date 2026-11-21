"""Build a self-contained Linux x86_64 distribution on a connected build machine."""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile

import zstandard


PROJECT = Path(__file__).resolve().parent.parent


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download(url: str, digest: str, destination: Path) -> None:
    if not destination.exists():
        temporary = destination.with_suffix(destination.suffix + ".partial")
        with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as output:
            shutil.copyfileobj(response, output)
        os.replace(temporary, destination)
    if sha256(destination) != digest:
        raise RuntimeError(f"SHA-256 mismatch: {destination}; remove that cache file and retry")


def runtime_licenses(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True)
    with archive.open("rb") as source:
        with zstandard.ZstdDecompressor().stream_reader(source) as reader:
            with tarfile.open(fileobj=reader, mode="r|") as package:
                found_metadata = False
                for member in package:
                    parts = Path(member.name).parts
                    if member.isfile() and (
                        member.name == "python/PYTHON.json"
                        or any("license" in part.lower() or part.upper().startswith("COPYING") for part in parts)
                    ):
                        relative = Path(*parts[1:])
                        if relative.is_absolute() or ".." in relative.parts:
                            raise RuntimeError("Unsafe upstream license path")
                        target = destination / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        data = package.extractfile(member)
                        assert data is not None
                        with data, target.open("wb") as output:
                            shutil.copyfileobj(data, output)
                        found_metadata |= member.name == "python/PYTHON.json"
                if not found_metadata:
                    raise RuntimeError("Upstream runtime metadata was not found")


def build(output: Path, cache: Path) -> Path:
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text())
    version = project["project"]["version"]
    name = f"lan-ops-agent-{version}-ubuntu22.04-x86_64"
    runtime = json.loads((PROJECT / "offline/runtime.json").read_text())
    output.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    download(runtime["runtime_url"], runtime["runtime_sha256"], cache / "python-runtime.tar.gz")
    download(runtime["metadata_url"], runtime["metadata_sha256"], cache / "python-full.tar.zst")
    subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=PROJECT / "portal", check=True)
    subprocess.run(["npm", "run", "build"], cwd=PROJECT / "portal", check=True)
    with tempfile.TemporaryDirectory(prefix="offline-stage-", dir=output) as temporary:
        stage = Path(temporary)
        root = stage / name
        root.mkdir()
        with tarfile.open(cache / "python-runtime.tar.gz") as archive:
            archive.extractall(root, filter="data")
        wheels = root / "wheels"
        wheels.mkdir()
        own_wheels = stage / "project-wheel"
        subprocess.run([
            sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps",
            "--wheel-dir", str(own_wheels), str(PROJECT),
        ], check=True)
        own_wheel, = own_wheels.glob("lan_ops_agent-*.whl")
        platforms = []
        for minor in range(35, 16, -1):
            platforms += ["--platform", f"manylinux_2_{minor}_x86_64"]
        for tag in ("manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64"):
            platforms += ["--platform", tag]
        python = root / "python/bin/python3"
        subprocess.run([
            str(python), "-I", "-m", "pip", "--isolated", "download", "--only-binary=:all:",
            "--dest", str(wheels), "--python-version", "3.12", "--implementation", "cp",
            "--abi", "cp312", "--abi", "abi3", "--abi", "none", *platforms, str(own_wheel),
        ], check=True)
        locked = {}
        for wheel in sorted(wheels.glob("*.whl")):
            with zipfile.ZipFile(wheel) as archive:
                metadata_path, = [path for path in archive.namelist() if path.endswith(".dist-info/METADATA")]
                metadata = email.parser.Parser().parsestr(archive.read(metadata_path).decode())
            package = metadata["Name"]
            if package in locked:
                raise RuntimeError(f"Multiple wheels resolved for {package}")
            locked[package] = f"{package}=={metadata['Version']} --hash=sha256:{sha256(wheel)}"
        (root / "requirements.lock").write_text("\n".join(locked[key] for key in sorted(locked)) + "\n")
        subprocess.run([
            str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
            "--no-index", "--no-cache-dir", "--no-compile", "--require-hashes",
            "--find-links", str(wheels), "-r", str(root / "requirements.lock"),
        ], check=True)
        subprocess.run([str(python), "-I", "-m", "pip", "--disable-pip-version-check", "check"], check=True)
        # Regenerate entry points without absolute build-machine interpreter paths.
        entry_points = json.loads(subprocess.check_output([
            str(python), "-I", "-c",
            "import importlib.metadata,json; print(json.dumps(["
            "{'name':e.name,'module':e.module,'attr':e.attr} "
            "for e in importlib.metadata.entry_points(group='console_scripts')]))",
        ], text=True))
        for entry in entry_points:
            if Path(entry["name"]).name != entry["name"] or not entry["attr"]:
                raise RuntimeError("Unsupported console entry point")
            script = root / "python/bin" / entry["name"]
            script.write_text(
                '#!/bin/sh\n\'\'\'exec\' "$(dirname -- "$0")/python3" -I "$0" "$@"\n\' \'\'\'\n'
                "import importlib\nimport sys\n"
                f"command = importlib.import_module({entry['module']!r})\n"
                f"for name in {entry['attr']!r}.split('.'):\n    command = getattr(command, name)\n"
                "if __name__ == '__main__':\n    sys.exit(command())\n"
            )
            script.chmod(0o755)
        subprocess.run([str(root / "python/bin/pip"), "--version"], check=True)
        runtime_licenses(cache / "python-full.tar.zst", root / "licenses/python-runtime")
        frontend_licenses = root / "licenses/frontend"
        frontend_licenses.mkdir(parents=True)
        for dependency in ("react", "react-dom", "scheduler", "zod"):
            package = PROJECT / "portal/node_modules" / dependency
            destination = frontend_licenses / dependency
            destination.mkdir()
            shutil.copy2(package / "package.json", destination / "package.json")
            found = False
            for file in package.iterdir():
                if file.is_file() and file.name.upper().startswith(("LICENSE", "COPYING")):
                    shutil.copy2(file, destination / file.name)
                    found = True
            if not found:
                raise RuntimeError(f"Missing frontend dependency license: {dependency}")
        for file in ("manage.py", "install.sh", "start.sh", "stop.sh", "status.sh", "OFFLINE_README.md"):
            shutil.copy2(PROJECT / "offline" / file, root / file)
            if file.endswith(".sh"):
                (root / file).chmod(0o755)
        shutil.copy2(PROJECT / "README.md", root / "README.md")
        info = {
            "application_version": version, "python": runtime,
            "target": "Ubuntu 22.04, x86_64, glibc >= 2.35",
            "dependency_count": len(locked),
            "dependencies": {key: value.split(" --hash=")[0] for key, value in locked.items()},
            "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT, text=True).strip(),
            "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=PROJECT, text=True).strip()),
        }
        (root / "BUILD_INFO.json").write_text(json.dumps(info, indent=2) + "\n")
        manifest = {}
        for file in sorted(root.rglob("*")):
            relative = str(file.relative_to(root))
            if file.is_symlink():
                manifest[relative] = {"link": os.readlink(file)}
            elif file.is_file():
                manifest[relative] = {"sha256": sha256(file)}
        (root / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        archive_path = output / f"{name}.tar.gz"
        temporary_archive = output / f"{name}.tar.gz.partial"
        with tarfile.open(temporary_archive, "w:gz") as archive:
            archive.add(root, arcname=name)
        os.replace(temporary_archive, archive_path)
        checksum = output / f"{name}.tar.gz.sha256"
        checksum.write_text(f"{sha256(archive_path)}  {archive_path.name}\n")
        print(f"Offline package: {archive_path}")
        print(f"SHA-256: {sha256(archive_path)}")
        print(f"Bundled Python dependencies: {len(locked)}")
        return archive_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    build(args.output.resolve(), args.cache.resolve())


if __name__ == "__main__":
    main()
