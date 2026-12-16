#!/usr/bin/env python3
"""Notebook regression check for a Qiskit pre-release canary image.

Runs the Qiskit documentation notebooks that upstream's own CI executes
as they are, without IBM credentials or mocks (group "normal" in
scripts/config/notebook-testing.toml; "local-sim" needs upstream's
fake-provider patch, so it would fail on every image) in two images: the published xl image
the canary was built on, and the canary itself. A notebook that passes on
the base and fails on the canary is a regression; that is the signal worth a
maintainer's look before the final release ships.

  rc-regress.py run IMAGE DOCS_DIR OUT_JSON
      Execute every listed notebook in IMAGE (amd64) and write
      {notebook: {"status": "ok"|"fail"|"timeout", "seconds": n, "error": str}}.
  rc-regress.py compare BASE_JSON RC_JSON --base TAG --rc VERSION --docs-sha SHA
      Print a Markdown report and write `regressions=N` to GITHUB_OUTPUT.

Used by rc-canary.yml (job `regress`). Report only: it never fails the run
because of a regression, and it never contacts Qiskit; upstream reports are
written by a maintainer.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

GROUPS = ("normal",)
CELL_TIMEOUT = 300      # seconds per cell, as upstream's "ci" strategy
NOTEBOOK_TIMEOUT = 900  # seconds per notebook, a hung kernel included
SLOWER_FACTOR = 2       # report a notebook that got this much slower...
SLOWER_MIN_SECONDS = 60  # ...and at least this many seconds slower
PLATFORM = "linux/amd64"  # what mybinder and most readers run


def notebooks(docs_dir):
    with open(os.path.join(docs_dir, "scripts/config/notebook-testing.toml"), "rb") as fh:
        config = tomllib.load(fh)
    out = []
    for group in GROUPS:
        out += config["groups"].get(group, {}).get("notebooks", [])
    return sorted(set(out))


def last_error(text):
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)  # nbconvert colors tracebacks
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for line in reversed(lines):
        if "Error" in line or "Exception" in line:
            return line[:300]
    return lines[-1][:300] if lines else ""


def run(image, docs_dir, out_json):
    # A fresh, writable copy per image: notebooks write files next to
    # themselves (e.g. save-circuits), and the base run must not leave
    # anything behind for the canary run.
    work = tempfile.mkdtemp(prefix="nb-")
    shutil.copytree(os.path.join(docs_dir, "docs"), os.path.join(work, "docs"))
    subprocess.run(["chmod", "-R", "a+rwX", work], check=True)
    name = f"rc-regress-{os.getpid()}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "--platform", PLATFORM,
         "-v", f"{work}:/work", image, "sleep", "infinity"],
        check=True, stdout=subprocess.DEVNULL,
    )
    results = {}
    try:
        for nb in notebooks(docs_dir):
            start = time.monotonic()
            # `timeout` runs inside the container, so a hung kernel is
            # killed there too (killing `docker exec` would not stop it).
            cmd = ["docker", "exec", name, "timeout", "-k", "10", str(NOTEBOOK_TIMEOUT),
                   "jupyter", "nbconvert", "--to", "notebook",
                   "--execute", f"--ExecutePreprocessor.timeout={CELL_TIMEOUT}",
                   "--output-dir", "/tmp/nbout", f"/work/{nb}"]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=NOTEBOOK_TIMEOUT + 60)
                rc = p.returncode
                stderr = p.stderr
            except subprocess.TimeoutExpired:
                # Backstop only; restart the container to clear whatever hung.
                subprocess.run(["docker", "restart", name], capture_output=True)
                rc, stderr = 124, ""
            if rc == 0:
                status, error = "ok", ""
            elif rc in (124, 137):
                status, error = "timeout", f"no result after {NOTEBOOK_TIMEOUT} s"
            else:
                status, error = "fail", last_error(stderr)
            seconds = round(time.monotonic() - start)
            results[nb] = {"status": status, "seconds": seconds, "error": error}
            print(f"{status:7} {seconds:5d}s  {nb}", flush=True)
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)
    with open(out_json, "w") as fh:
        json.dump(results, fh, indent=1, sort_keys=True)


def compare(base_json, rc_json, base_tag, rc, docs_sha):
    with open(base_json) as fh:
        base = json.load(fh)
    with open(rc_json) as fh:
        cand = json.load(fh)
    regressed, fixed, both_fail, slower = [], [], [], []
    for nb in sorted(set(base) | set(cand)):
        b, c = base.get(nb), cand.get(nb)
        if not b or not c:
            continue
        b_ok, c_ok = b["status"] == "ok", c["status"] == "ok"
        if b_ok and not c_ok:
            regressed.append((nb, c))
        elif c_ok and not b_ok:
            fixed.append(nb)
        elif not b_ok:
            both_fail.append((nb, c))
        elif (c["seconds"] >= SLOWER_FACTOR * b["seconds"]
              and c["seconds"] - b["seconds"] >= SLOWER_MIN_SECONDS):
            slower.append((nb, b["seconds"], c["seconds"]))
    ok = sum(1 for nb in cand if cand[nb]["status"] == "ok")
    out = [
        f"### Notebook regressions: qiskit {rc} vs `{base_tag}`",
        "",
        f"Qiskit/documentation `{docs_sha[:12]}`, groups {', '.join(GROUPS)}: "
        f"{len(cand)} notebooks, {ok} pass on the canary.",
        "",
        f"**Regressions (pass on the base, fail on {rc}): {len(regressed)}**",
    ]
    out += [f"- `{nb}` ({r['status']}): {r['error']}" for nb, r in regressed] or ["- none"]
    if slower:
        out += ["", f"**Slower by {SLOWER_FACTOR}x or more:**"]
        out += [f"- `{nb}`: {b} s -> {c} s" for nb, b, c in slower]
    if fixed:
        out += ["", "**Fixed (fail on the base, pass on the canary):**"]
        out += [f"- `{nb}`" for nb in fixed]
    if both_fail:
        out += ["", f"<details><summary>Fail on both ({len(both_fail)}, not a regression)</summary>", ""]
        out += [f"- `{nb}` ({r['status']}): {r['error']}" for nb, r in both_fail]
        out += ["", "</details>"]
    print("\n".join(out))
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as fh:
            fh.write(f"regressions={len(regressed)}\n")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("image")
    r.add_argument("docs_dir")
    r.add_argument("out_json")
    c = sub.add_parser("compare")
    c.add_argument("base_json")
    c.add_argument("rc_json")
    c.add_argument("--base", required=True)
    c.add_argument("--rc", required=True)
    c.add_argument("--docs-sha", required=True)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.image, a.docs_dir, a.out_json)
    else:
        compare(a.base_json, a.rc_json, a.base, a.rc, a.docs_sha)


if __name__ == "__main__":
    sys.exit(main())
