"""Reproduce manuscript tables with the same function used by pdmguard bench."""
import sys
from pathlib import Path
# Source checkout convenience; installed/extracted examples use the installed package.
root = Path(__file__).resolve().parents[1]
if (root / "pdmguard" / "__init__.py").is_file():
    sys.path.insert(0, str(root))
from pdmguard.cli import main
if __name__ == "__main__":
    raise SystemExit(main(["bench"] + sys.argv[1:]))
