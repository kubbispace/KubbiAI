"""Measure verification cost with synthetic credentials; never cache authorization decisions here."""

import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import jwt

from kubbiai.auth import Authenticator
from kubbiai.demo import create_demo, demo_settings


def main():
    with tempfile.TemporaryDirectory(prefix="harness-benchmark-") as directory:
        root = Path(directory)
        create_demo(root)
        auth = Authenticator(demo_settings(root))
        token = (root / "analyst.token").read_text()
        with patch.object(jwt.PyJWK, "from_dict", wraps=jwt.PyJWK.from_dict) as build:
            started = time.perf_counter()
            for _ in range(5000):
                auth.verify(token)
            result = {
                "verifications": 5000,
                "seconds": time.perf_counter() - started,
                "rsa_key_constructions": build.call_count,
            }
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
