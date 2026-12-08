"""The connector manifests shipped with the platform (`integrations/manifests/*.yaml`), read and checked
once at import: a broken manifest stops the gateway at startup instead of failing a read later."""

from __future__ import annotations

from pathlib import Path

from kubbiai.platform.integrations.domain.finding import check_mapping
from kubbiai.platform.integrations.domain.manifest import Manifest, parse_manifest

FOLDER = Path(__file__).resolve().parents[1] / "manifests"
ORDER = ("elk", "crowdstrike", "artex", "cloudflare", "panos", "fortigate")


def load(folder: Path = FOLDER) -> dict[str, Manifest]:
    found = {}
    for path in sorted(folder.glob("*.yaml")):
        manifest = parse_manifest(path.read_text(encoding="utf-8"))
        if manifest.available and manifest.streams:
            check_mapping(manifest.mapping)
        if manifest.id in found:
            raise ValueError(f"duplicate_manifest:{manifest.id}")
        found[manifest.id] = manifest
    return dict(
        sorted(found.items(), key=lambda item: ORDER.index(item[0]) if item[0] in ORDER else len(ORDER))
    )


MANIFESTS = load()
