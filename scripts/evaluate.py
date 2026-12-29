"""Entry point for the Phase 7 offline synthetic evaluation harness."""

import runpy
from pathlib import Path


def main() -> None:
    """Run the backend harness with its original command-line arguments."""
    harness = Path(__file__).resolve().parents[1] / "backend" / "scripts" / "evaluate.py"
    runpy.run_path(str(harness), run_name="__main__")


if __name__ == "__main__":
    main()
