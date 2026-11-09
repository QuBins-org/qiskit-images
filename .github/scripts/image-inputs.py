#!/usr/bin/env python3
"""Print the repo paths one build target is made of, one per line.

That is the Dockerfile, docker/, the target's versions/<v>/ directory and
every requirements file it pulls in through -r/-c, transitively (e.g.
2.5-xxl -> 2.5-xl -> _xl-base.txt).

build-matrix.yml uses the list twice: the build job dates the image's
reproducible-layer epoch by the last commit touching these paths, and the
nightly scan job rebuilds a published image whose revision predates a
change to them.
"""
import os
import re
import sys


def image_inputs(version: str) -> list[str]:
    start = os.path.normpath(f"versions/{version}/requirements.txt")
    out = {"Dockerfile", "docker", os.path.dirname(start)}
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


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} VERSION")
    print("\n".join(image_inputs(sys.argv[1])))
