# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the voice models pinned in gloxi.voice.models against GitHub, PyPI and Hugging Face.

    uv run python tools/check_voice.py

It needs the network (GITHUB_TOKEN raises the API limit): CI runs it when a
pull request changes a pin, and upstream-watch.yml every night. The
sherpa-onnx releases list each file with its size and SHA-256 digest, and so
does PyPI's JSON for a wheel and Hugging Face's tree of a commit (a small file
that is not in LFS is downloaded and hashed); on a mismatch the published values are printed,
so that an update is a copy.
"""

from __future__ import annotations

import hashlib
import os
import sys

import httpx

from gloxi.voice.models import HUGGING_FACE, PACKS, PYPI, RELEASES

API = "https://api.github.com/repos/k2-fsa/sherpa-onnx/releases"
PYPI_JSON = "https://pypi.org/pypi/{project}/{version}/json"


def assets(client: httpx.Client, tag: str) -> dict[str, dict]:
    release = client.get(f"{API}/tags/{tag}")
    release.raise_for_status()
    found: dict[str, dict] = {}
    url = f"{API}/{release.json()['id']}/assets?per_page=100"
    while url:
        page = client.get(url)
        page.raise_for_status()
        found.update({a["name"]: a for a in page.json()})
        url = page.links.get("next", {}).get("url")
    return found


def pypi_file(client: httpx.Client, filename: str) -> dict | None:
    """PyPI's entry for a wheel, as {"digest": "sha256:…", "size": n}."""
    project, version = filename.split("-")[:2]
    page = client.get(PYPI_JSON.format(project=project, version=version))
    page.raise_for_status()
    for entry in page.json()["urls"]:
        if entry["filename"] == filename:
            return {"digest": "sha256:" + entry["digests"]["sha256"], "size": entry["size"]}
    return None


def hugging_face_file(client: httpx.Client, url: str) -> dict | None:
    """The file of ``…/<owner>/<repo>/resolve/<commit>/<name>``, as for PyPI."""
    repo, rest = url.removeprefix(HUGGING_FACE + "/").split("/resolve/", 1)
    commit, name = rest.split("/", 1)
    tree = client.get(f"{HUGGING_FACE}/api/models/{repo}/tree/{commit}")
    tree.raise_for_status()
    for entry in tree.json():
        if entry["path"] == name:
            if "lfs" in entry:
                return {"digest": "sha256:" + entry["lfs"]["oid"], "size": entry["lfs"]["size"]}
            content = client.get(url)
            content.raise_for_status()
            digest = hashlib.sha256(content.content).hexdigest()
            return {"digest": "sha256:" + digest, "size": len(content.content)}
    return None


def main() -> int:
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    failed = 0
    published: dict[str, dict[str, dict]] = {}
    # The GitHub token goes to GitHub only.
    with (
        httpx.Client(headers=headers, timeout=30, follow_redirects=True) as client,
        httpx.Client(timeout=30, follow_redirects=True) as anonymous,
    ):
        for model in (f for pack in PACKS for f in pack.files):
            if model.url.startswith(PYPI + "/"):
                name, where = model.filename, "PyPI"
                asset = pypi_file(anonymous, name)
            elif model.url.startswith(HUGGING_FACE + "/"):
                name, where = model.filename, "Hugging Face"
                asset = hugging_face_file(anonymous, model.url)
            else:
                tag, name = model.url.removeprefix(RELEASES + "/").split("/", 1)
                where = f"the {tag} release"
                if tag not in published:
                    published[tag] = assets(client, tag)
                asset = published[tag].get(name)
            if asset is None:
                print(f"{name}: not in {where}", file=sys.stderr)
                failed = 1
                continue
            digest = (asset.get("digest") or "").removeprefix("sha256:")
            if (digest, asset["size"]) != (model.sha256, model.size):
                pinned = f"sha256={model.sha256} size={model.size}"
                print(f"{name}: pinned {pinned}", file=sys.stderr)
                print(f"{name}: published sha256={digest} size={asset['size']}", file=sys.stderr)
                failed = 1
            else:
                print(f"{name}: matches {where} ({asset['size']} bytes)")
    return failed


if __name__ == "__main__":
    sys.exit(main())
