#!/usr/bin/env python3
"""tools/image-contents.py IMAGE ALLOWED — what is in an image beyond its base, and that nothing else is.

The image is read as docker writes it out (`docker save`): each layer that is not one of the base's, file by file. The base is
the last FROM of the Dockerfile beside ALLOWED, by its digest. Every file is one of
  - a package's of the system (dpkg's list) or of Python (the package's own RECORD): the package is named here;
  - ours: under a path that ALLOWED lists, one to a line (a folder ends with /);
  - anything else: that is an error.
And in no file, whoever's, and in no variable or build step of the image is there a private key or a token; in ours there is
no address of a private network either. Where one is found that is none (an example in a library), ALLOWED says so with a
line `known <path>`, and why in a comment. Ends with 1 when something is not as it must be.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SECRET = re.compile(rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----\s+[A-Za-z0-9+/=]{16}|\bgh[pousr]_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{40}"
                    rb"|\bAKIA[0-9A-Z]{16}\b|\btskey-[a-z]+-[A-Za-z0-9]{8}")
ADDRESS = re.compile(rb"\b(?:10\.[0-9]{1,3}|192\.168|172\.(?:1[6-9]|2[0-9]|3[01])|100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7]))\.[0-9]{1,3}\.?[0-9]{0,3}\b")
KEYLIKE = re.compile(r"(^|/)(\.env[^/]*|\.git|\.ssh|id_(rsa|ed25519|ecdsa)|[^/]*\.(key|p12|pfx|jwt))(/|$)")
# what building leaves behind by itself
BYPRODUCT = re.compile(r"^(etc/(passwd|group|shadow|gshadow|subuid|subgid)-?|etc/ld\.so\.cache|var/lib/dpkg/.*|var/log/.*|var/cache/(ldconfig|debconf|apt)/.*|"
                       r"usr/local/lib/python3\.[0-9]+/(.*/)?__pycache__/[^/]+\.pyc|"      # pip ran: bytecode of the base's own library
                       r"root/\.(cache|npm)/.*|tmp/.*|etc/\.pwd\.lock|var/lib/(apt|systemd)/.*|run/.*|proc/.*|sys/.*|dev/.*)$")


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def base_of(dockerfile: Path) -> str:
    return re.findall(r"(?m)^FROM (\S+@sha256:[0-9a-f]{64})(?:\s|$)", dockerfile.read_text())[-1]


def main(image: str, allowed: Path) -> int:
    lines = [line for line in allowed.read_text().split("\n") if line and not line.startswith("#")]
    ours = [line for line in lines if not line.startswith("known ")]
    seen = [line.removeprefix("known ") for line in lines if line.startswith("known ")]
    base = base_of(allowed.with_name("Dockerfile"))
    if subprocess.run(["docker", "image", "inspect", base], capture_output=True).returncode:
        docker("pull", "-q", base)
    under = json.loads(docker("image", "inspect", base))[0]["RootFS"]["Layers"]
    said = json.loads(docker("image", "inspect", image))[0]
    if said["RootFS"]["Layers"][:len(under)] != under:
        raise SystemExit(f"{image} is not built on {base}")
    files: dict[str, bytes] = {}
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["docker", "save", "-o", f"{d}/i.tar", image], check=True)
        with tarfile.open(f"{d}/i.tar") as t:
            for layer in json.load(t.extractfile("manifest.json"))[0]["Layers"][len(under):]:
                with tarfile.open(fileobj=t.extractfile(layer)) as one:
                    for m in one:
                        if m.isfile():
                            files[m.name.removeprefix("./")] = one.extractfile(m).read()
                        elif m.issym() or m.islnk():
                            files[m.name.removeprefix("./")] = b""
    wrong, owned, packages = [], set(), []
    for name, data in files.items():
        if m := re.fullmatch(r"var/lib/dpkg/info/([^/:]+)(?::[a-z0-9]+)?\.list", name):
            packages.append(f"{m[1]} (system)")
            owned |= {line.lstrip("/") for line in data.decode().split("\n")}
        elif m := re.fullmatch(r"(.*site-packages)/([^/]+)-([^/-]+)\.dist-info/RECORD", name):
            packages.append(f"{m[2]} {m[3]}")
            for line in data.decode().split("\n"):
                path = Path("/", m[1], line.split(",")[0]).as_posix()
                while (shorter := re.sub(r"/[^/]+/\.\./", "/", path, count=1)) != path:
                    path = shorter
                owned.add(path.lstrip("/"))
    owned |= {f"usr/{p}" for p in owned}                 # /lib is a link to /usr/lib
    known = lambda n: n in owned or re.sub(r"__pycache__/([^/]+)\.cpython-[0-9]+(\.opt-[12])?\.pyc$", r"\1.py", n) in owned  # noqa: E731
    mine = []
    for name, data in sorted(files.items()):
        if not data and "/.wh." in f"/{name}":
            continue                                        # a file taken away
        under_one = lambda paths: any(name == p or (p.endswith("/") and name.startswith(p)) for p in paths)  # noqa: E731,B023
        is_ours, looked_at = under_one(ours), under_one(seen)
        if is_ours:
            mine.append(name)
            if (m := ADDRESS.search(data)) and not looked_at:
                wrong.append(f"{name}: an address of a private network ({m[0].decode()})")
        elif not known(name) and not BYPRODUCT.match(name):
            wrong.append(f"{name}: of no package, and not allowed in {allowed}")
        if (is_ours or not known(name)) and KEYLIKE.search(name):
            wrong.append(f"{name}: by its name a key or a setting")
        if SECRET.search(data) and not looked_at:
            wrong.append(f"{name}: a private key or a token is in it")
    steps = json.dumps([said["Config"].get("Env"), said["Config"].get("Labels"), docker("history", "--no-trunc", "--format", "{{.CreatedBy}}", image)])
    if SECRET.search(steps.encode()) or re.search(r"(?i)\b[A-Z_]*(TOKEN|SECRET|PASSWORD|API_KEY)=\w", steps):
        wrong.append("a variable or a build step of the image: a private key or a token is in it")
    print(f"{image}\n  on {base}\n  user {said['Config'].get('User') or 'root'}, {sum(map(len, files.values())) / 1e6:.0f} MB beyond the base")
    print(f"  packages ({len(packages)}): {', '.join(sorted(packages, key=str.lower))}")
    print(f"  ours ({len(mine)}):", *mine, sep="\n    ")
    for w in wrong:
        print(f"WRONG  {w}")
    return 1 if wrong else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    raise SystemExit(main(sys.argv[1], Path(sys.argv[2])))
