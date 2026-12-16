#!/usr/bin/env python3
"""Would a rebuild today install newer packages than a published image has?

Runs inside the pinned base image (the Dockerfile's FROM), where a real
build resolves its requirements, so the answer matches what a rebuild
would do:

  1. pip resolves versions/<v>/requirements.txt as a dry run, the same
     way the Dockerfile's first pip step does.
  2. Each package the requirements files name (following -r includes) is
     compared with the version the published image has, from the image's
     Trivy report (--list-all-pkgs).
  3. A named package the rebuild would install at a newer version, or that
     the image lacks, is drift.

Indirect dependencies are left out on purpose: in a ~220-package image one
of them has a new release almost every day, which would rebuild the
current images nightly. They come along with the next rebuild anyway, and
one that fixes a vulnerability triggers a rebuild through the scan.

Drift means a rebuild brings something new (e.g. a Qiskit patch release);
no drift means it would reproduce the image, so it can be skipped.

Two kinds of requirement lines are left out, both pinned elsewhere and
unable to drift: packages docker/build-wheels.txt builds from source
(the dry run has no wheels stage), and VCS requirements pinned to a commit
(the base image has no git).

Usage (in the base image):
  drift.py --repo /repo --version 2.6-xl --trivy /scan.json
Exit status: 0 no drift, 3 drift (printed one per line), 1 no answer.

Without --trivy it only resolves and prints the resolution (name==version,
one per line); the PR check in build-matrix.yml uses that, so both strip
the requirements the same way. Exit status 0, or 1 if pip cannot resolve.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    from packaging.version import InvalidVersion, Version
except ImportError:  # pip always vendors it
    from pip._vendor.packaging.version import InvalidVersion, Version


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def req_name(line):
    """Normalized project name of a requirement line, "" for none."""
    bare = line.split("#", 1)[0].strip()
    if not bare or bare.startswith("-"):
        return ""
    return norm(re.split(r"[=<>~!;\[ @]", bare, maxsplit=1)[0])


def is_newer(new, old):
    try:
        return Version(new) > Version(old)
    except InvalidVersion:
        return new != old


def installed_from_trivy(report):
    """{normalized name: version} of the Python packages in a Trivy report."""
    out = {}
    for result in report.get("Results") or []:
        if result.get("Type") != "python-pkg":
            continue
        for pkg in result.get("Packages") or []:
            out[norm(pkg["Name"])] = pkg["Version"]
    return out


def resolved_from_pip(report):
    """{normalized name: version} of what a pip --report would install."""
    return {norm(i["metadata"]["name"]): i["metadata"]["version"] for i in report.get("install", [])}


def drift(resolved, installed):
    """Sorted lines describing what a rebuild would change."""
    lines = []
    for name, new in sorted(resolved.items()):
        old = installed.get(name)
        if old is None:
            lines.append(f"{name}: not in the image -> {new}")
        elif is_newer(new, old):
            lines.append(f"{name}: {old} -> {new}")
    return lines


def declared(requirements):
    """Normalized names a requirements file names, following -r includes."""
    names = set()
    with open(requirements) as fh:
        for line in fh:
            bare = line.split("#", 1)[0].strip()
            if bare.startswith("-r "):
                names |= declared(os.path.join(os.path.dirname(requirements), bare[3:].strip()))
            elif req_name(bare):
                names.add(req_name(bare))
    return names


def source_built(build_wheels):
    """Names docker/build-wheels.txt builds on every arch (no marker)."""
    with open(build_wheels) as fh:
        return {req_name(line) for line in fh if "platform_machine" not in line} - {""}


def strip_requirements(versions_dir, skip):
    """A copy of versions/ without the lines the dry run cannot handle."""
    tree = tempfile.mkdtemp(prefix="drift-")
    dest = os.path.join(tree, "versions")
    shutil.copytree(versions_dir, dest)
    for root, _, files in os.walk(dest):
        for f in files:
            if not f.endswith(".txt"):
                continue
            path = os.path.join(root, f)
            with open(path) as fh:
                lines = fh.readlines()
            keep = [line for line in lines
                    if "@ git+" not in line and req_name(line) not in skip]
            with open(path, "w") as fh:
                fh.writelines(keep)
    return dest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--trivy", help="the image's Trivy report; without it, only resolve")
    a = ap.parse_args()
    installed = None
    if a.trivy:
        with open(a.trivy) as fh:
            installed = installed_from_trivy(json.load(fh))
        if not installed:
            print("no Python packages in the Trivy report (was it run with --list-all-pkgs?)")
            return 1
    dest = strip_requirements(
        os.path.join(a.repo, "versions"),
        source_built(os.path.join(a.repo, "docker/build-wheels.txt")),
    )
    requirements = os.path.join(dest, a.version, "requirements.txt")
    named = declared(requirements)
    p = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--dry-run", "--quiet",
         "--report", "-", "-r", requirements],
        capture_output=True, text=True,
    )
    shutil.rmtree(os.path.dirname(dest), ignore_errors=True)
    if p.returncode != 0:
        print(p.stderr.strip()[-4000:], file=sys.stderr)
        print(f"pip could not resolve: {p.stderr.strip().splitlines()[-1:] or ['?']}")
        return 1
    resolved = resolved_from_pip(json.loads(p.stdout))
    if installed is None:
        print("\n".join(f"{n}=={v}" for n, v in sorted(resolved.items())))
        return 0
    lines = drift({n: v for n, v in resolved.items() if n in named}, installed)
    print("\n".join(lines))
    return 3 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
