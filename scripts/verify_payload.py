"""Check each downloaded Rust CI artifact before attaching release checksums."""
from pathlib import Path
import sys

from pack_rust import validate

if __name__ == "__main__":
    package, rid, version = sys.argv[1:]
    validate(Path(package), rid, version)
