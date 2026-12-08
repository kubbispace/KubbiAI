"""Build the standalone Pi client, optionally bundling the pinned OpenCode client."""

import argparse
import base64
import hashlib
import io
import json
import os
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path


def download_binary(target, output):
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "config/opencode-artifacts.json").read_text())
    item = manifest["artifacts"][target]
    cache = root / ".local" / "downloads" / (target + "-" + manifest["version"] + ".tgz")
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not cache.exists():
        with urllib.request.urlopen(item["url"], timeout=60) as response:
            data = response.read(150_000_001)
        if len(data) > 150_000_000:
            raise ValueError("oversized_artifact")
        cache.write_bytes(data)
    data = cache.read_bytes()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != item["sha512"]:
        raise ValueError("artifact_checksum_mismatch")
    name = "opencode.exe" if target.startswith("windows-") else "opencode"
    output.mkdir(parents=True, exist_ok=True)
    destination = output / name
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        source = next(m for m in archive.getmembers() if m.name.endswith("/bin/" + name) and m.isfile())
        # Extract a single validated member; never accept archive paths or symlinks.
        with archive.extractfile(source) as handle:
            destination.write_bytes(handle.read())
    destination.chmod(0o755)
    return destination


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=("linux-amd64", "linux-arm64", "windows-amd64"), required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--runtime-only", action="store_true")
    parser.add_argument("--engine", choices=("pi", "opencode"), default="pi")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output or root / "dist" / "cli" / args.target
    if args.runtime_only:
        print(download_binary(args.target, output))
        return
    output.mkdir(parents=True, exist_ok=True)
    included = ["Go-THIRD-PARTY.txt", "README.txt"]
    if args.engine == "opencode":
        included.append(download_binary(args.target, output).name)
        (output / "OpenCode-LICENSE.txt").write_text((root / "config/OpenCode-LICENSE.txt").read_text())
        included.append("OpenCode-LICENSE.txt")
    goos, goarch = args.target.split("-")
    suffix = ".exe" if goos == "windows" else ""
    included.append("kubbi" + suffix)
    subprocess.run(
        ["go", "build", "-trimpath", "-o", str((output / ("kubbi" + suffix)).resolve()), "."],
        cwd=root / "cli",
        env={**os.environ, "GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0"},
        check=True,
    )
    (output / "README.txt").write_text(
        "KubbiAI 0.6\n\nExecute: kubbi ai --server https://SEU-GATEWAY\n"
        "O login abre o navegador. O modo Pi funciona sem Node/Python/OpenCode no computador do analista.\n"
        "Comandos: kubbi ai sessions | kubbi ai --session ID | kubbi ai web | kubbi ai logout\n"
    )
    modules = subprocess.check_output(["go", "list", "-m", "-json", "all"], cwd=root / "cli", text=True)
    decoder = json.JSONDecoder()
    notices = []
    while modules.strip():
        item, end = decoder.raw_decode(modules.lstrip())
        modules = modules.lstrip()[end:]
        if item.get("Main") or not item.get("Dir"):
            continue
        for filename in ("LICENSE", "LICENSE.md", "LICENSE.txt", "PATENTS", "COPYING"):
            license_file = Path(item["Dir"]) / filename
            if license_file.is_file():
                notices.append(
                    f"{item['Path']} {item.get('Version', '')} — {filename}\n\n" + license_file.read_text()
                )
    (output / "Go-THIRD-PARTY.txt").write_text("\n\n".join(notices))
    checksums = {name: hashlib.sha256((output / name).read_bytes()).hexdigest() for name in included}
    (output / "SHA256SUMS").write_text(
        "".join(f"{value}  {name}\n" for name, value in sorted(checksums.items()))
    )
    bundle = output.with_suffix(".zip")
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in [*included, "SHA256SUMS"]:
            archive.write(output / name, name)
    print(bundle)


if __name__ == "__main__":
    main()
