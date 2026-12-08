import subprocess
import sys
from pathlib import Path

paths = sorted(str(p) for p in Path("cli").glob("*.go"))
result = subprocess.run(["gofmt", "-l", *paths], check=True, capture_output=True, text=True)
if result.stdout:
    print("Run gofmt on:\n" + result.stdout)
    sys.exit(1)
