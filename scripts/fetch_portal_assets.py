"""Download the patient portal's pose assets into interfaces/portal_static/vendor/ (gitignored).

    .venv/bin/python scripts/fetch_portal_assets.py

Patients' browsers must load the pose library and model from Limber itself, never from another
site (spec 007, FR-018). This script is the only place that talks to those sites: it downloads
pinned versions and refuses any file whose SHA-256 differs from the one recorded here on
2026-09-21, when the model comparison in specs/007-online-patient-view/research.md was run.
All assets are Apache-2.0 (TensorFlow.js, pose-detection, MoveNet SinglePose Lightning v4).

    .venv/bin/python scripts/fetch_portal_assets.py --thunder

also downloads MoveNet SinglePose Thunder v4 for the pose-engine benchmark (spec 022) into
data/pose-benchmark/vendor/ (gitignored). Limber never serves it: only scripts/browser_points.py loads it.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
VENDOR = REPO / "interfaces" / "portal_static" / "vendor"
CDN = "https://cdn.jsdelivr.net/npm/"
HUB = "https://tfhub.dev/google/tfjs-model/movenet/singlepose/lightning/4/"

# relative path -> (url, sha256)
ASSETS: Dict[str, Tuple[str, str]] = {
    "tf-core.min.js": (CDN + "@tensorflow/tfjs-core@4.22.0/dist/tf-core.min.js",
                       "0924438788ff7da57b14d0f7c45a05d81611a5a4b52653da6d065e86d348757c"),
    "tf-converter.min.js": (CDN + "@tensorflow/tfjs-converter@4.22.0/dist/tf-converter.min.js",
                            "0cf35a2982b637997e8cae097c991c0123b7d5393b3d45730aa732b907c6cd1b"),
    "tf-backend-webgl.min.js": (CDN + "@tensorflow/tfjs-backend-webgl@4.22.0/dist/tf-backend-webgl.min.js",
                                "b41fcbb4aee7721af0cc77ecfede60b44ad4ed6d5782a8392b84f774f4359a45"),
    "pose-detection.min.js": (CDN + "@tensorflow-models/pose-detection@2.1.3/dist/pose-detection.min.js",
                              "eedb38254421de21571e88db202382104b98f36de221a94f956d7bd01f43abcd"),
    "lightning/model.json": (HUB + "model.json?tfjs-format=file",
                             "c65a3447162efa0c42af29498a4b151f4415b36ff3ae6fae2b28a32e840dcbfb"),
    "lightning/group1-shard1of2.bin": (HUB + "group1-shard1of2.bin?tfjs-format=file",
                                       "b42c3232bf13b0efc691d3f0693dd3fc74404f709b1deee0a271828af6dbbea2"),
    "lightning/group1-shard2of2.bin": (HUB + "group1-shard2of2.bin?tfjs-format=file",
                                       "8253ab965aa3122c08f331777ca395ce9ca19bb9e7cb278b99de1c46dbdeb6dc"),
}


# MoveNet SinglePose Thunder v4 (Apache-2.0), for the benchmark only (spec 022, D1). Hashes recorded on 2026-12-30;
# tfhub.dev and Kaggle's archive served byte-identical files that day.
THUNDER_HUB = "https://tfhub.dev/google/tfjs-model/movenet/singlepose/thunder/4/"
BENCH_VENDOR = REPO / "data" / "pose-benchmark" / "vendor"
BENCH_ASSETS: Dict[str, Tuple[str, str]] = {
    "thunder/model.json": (THUNDER_HUB + "model.json?tfjs-format=file",
                           "957721af760b24a1abc93ce5d42caf0cb7795723ab873d3791f5f42f5cb8c7ca"),
    "thunder/group1-shard1of3.bin": (THUNDER_HUB + "group1-shard1of3.bin?tfjs-format=file",
                                     "58dd47fd600a4849c342ce14e2ec32102744ca3d5f7fd9e6888d284f7f922cba"),
    "thunder/group1-shard2of3.bin": (THUNDER_HUB + "group1-shard2of3.bin?tfjs-format=file",
                                     "08da980bc00886854f29b49b9c14528cd41626c0498c67b450de394713f1d0bc"),
    "thunder/group1-shard3of3.bin": (THUNDER_HUB + "group1-shard3of3.bin?tfjs-format=file",
                                     "c1c6b712e33456aa95aa556b6425528d04fe8730ce9b92de38ec58e947fede34"),
}


# Where the same files can also be found when the main source fails (issue #53: tfhub.dev has answered 404). Every
# file taken from a mirror is held to the same SHA-256 as above. Kaggle's archive was checked on 2026-11-11: its
# model.json and both shards match the hashes recorded here exactly.
MIRRORS: Dict[str, str] = {
    "lightning/": "https://www.kaggle.com/api/v1/models/google/movenet/tfJs/singlepose-lightning/4/download",
    "thunder/": "https://www.kaggle.com/api/v1/models/google/movenet/tfJs/singlepose-thunder/4/download",
}


def _from_archive(archive: bytes, name: str) -> bytes:
    """One file, by its base name, from a .tar.gz archive."""
    import io
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.isfile() and Path(member.name).name == name:
                return tar.extractfile(member).read()
    raise OSError(f"{name} is not in the mirror archive")


# tfhub.dev and Kaggle answer 404 to Python's default User-Agent ("Python-urllib/3.x"): the cause of issue #53.
USER_AGENT = "limber-fetch-portal-assets/1.0"


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 — fixed https URLs above
        return response.read()


def fetch(dest: Path = VENDOR, assets: Dict[str, Tuple[str, str]] = ASSETS,
          download: Callable[[str], bytes] = _download, log: Callable[[str], None] = print,
          mirrors: Optional[Dict[str, str]] = None) -> List[Path]:
    """Download what is missing or wrong. A file is written only after its hash matches.
    Raises ValueError naming the file when a download does not match its recorded hash. When a download fails
    (not when it mismatches, which could mean tampering), the file is taken from its mirror archive instead."""
    mirrors = MIRRORS if mirrors is None else mirrors
    archives: Dict[str, bytes] = {}

    def get(rel: str, url: str) -> bytes:
        try:
            return download(url)
        except OSError as err:
            prefix = next((p for p in mirrors if rel.startswith(p)), None)
            if prefix is None:
                raise
            log(f"mirror   {rel} ({err})")
            if prefix not in archives:
                archives[prefix] = download(mirrors[prefix])
            return _from_archive(archives[prefix], Path(rel).name)

    written: List[Path] = []
    for rel, (url, expected) in assets.items():
        target = dest / rel
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            log(f"ok       {rel}")
            continue
        data = get(rel, url)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected:
            raise ValueError(f"{rel}: the download's SHA-256 is {actual}, expected {expected}. Nothing was written "
                             f"for this file; do not use it.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append(target)
        log(f"fetched  {rel} ({len(data) // 1024} KB)")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dest", default=str(VENDOR))
    parser.add_argument("--thunder", action="store_true",
                        help="also fetch MoveNet Thunder for the benchmark, into data/pose-benchmark/vendor/")
    args = parser.parse_args()
    try:
        fetch(Path(args.dest))
        if args.thunder:
            fetch(BENCH_VENDOR, BENCH_ASSETS)
    except (ValueError, OSError) as err:
        print(f"Failed: {err}", file=sys.stderr)
        return 1
    print(f"Pose assets are in {args.dest}" + (f" and {BENCH_VENDOR}" if args.thunder else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
