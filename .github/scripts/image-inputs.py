#!/usr/bin/env python3
"""Facts about build targets that build-matrix.yml needs in several jobs.

  image-inputs.py VERSION
      The repo paths one target is made of, one per line: the Dockerfile,
      docker/, the target's versions/<v>/ directory and every requirements
      file it pulls in through -r/-c, transitively (e.g. 2.5-xxl -> 2.5-xl
      -> _xl-base.txt). The build job dates the image's reproducible-layer
      epoch by the last commit touching these paths, and the nightly scan
      rebuilds a published image whose revision predates a change to them.
  image-inputs.py --own VERSION
      The same without the shared ones (Dockerfile, docker/ and shared
      includes such as versions/_xl-base.txt): a change to these was made
      for this target (or one it includes), so the nightly scan rebuilds
      even a monthly image right away.
  image-inputs.py --touched VERSION... < CHANGED_FILES
      The VERSIONs whose requirements a change touches, in the given order.
      The Dockerfile and docker/ are left out: they are in every target, and
      the PR planner treats them as universal inputs instead.
  image-inputs.py --current VERSION...
      The VERSIONs of the two newest Qiskit minors (VERSIONs newest first),
      which the nightly scan keeps current; all others are rebuilt monthly.
"""
import os
import re
import sys

UNIVERSAL = ("Dockerfile", "docker")
CURRENT_MINORS = 2


def image_inputs(version: str) -> list[str]:
    start = os.path.normpath(f"versions/{version}/requirements.txt")
    out = {*UNIVERSAL, os.path.dirname(start)}
    todo, seen = [start], set()
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        out.add(f)
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*-[rc]\s+(\S+)", line)
                if m:
                    todo.append(os.path.normpath(os.path.join(os.path.dirname(f), m.group(1))))
    return sorted(out)


def own_inputs(version: str) -> list[str]:
    """Inputs inside a target's directory, this one's or an included one's."""
    return [p for p in image_inputs(version) if p not in UNIVERSAL
            and not (os.path.dirname(p) == "versions" and os.path.isfile(p))]


def touched(versions: list[str], changed: list[str]) -> list[str]:
    def hit(path):
        return any(c == path or c.startswith(path + "/") for c in changed)
    return [v for v in versions if any(hit(p) for p in image_inputs(v) if p not in UNIVERSAL)]


def current(versions: list[str]) -> list[str]:
    minors = list(dict.fromkeys(v.split("-", 1)[0] for v in versions))[:CURRENT_MINORS]
    return [v for v in versions if v.split("-", 1)[0] in minors]


def main(argv):
    if len(argv) == 1 and not argv[0].startswith("-"):
        return image_inputs(argv[0])
    if len(argv) == 2 and argv[0] == "--own":
        return own_inputs(argv[1])
    if argv[:1] == ["--touched"]:
        return touched(argv[1:], [line.strip() for line in sys.stdin if line.strip()])
    if argv[:1] == ["--current"]:
        return current(argv[1:])
    sys.exit(f"usage: {sys.argv[0]} [--own] VERSION | --touched VERSION... | --current VERSION...")


if __name__ == "__main__":
    for line in main(sys.argv[1:]):
        print(line)
