"""Scan tracked and ordinary untracked repository files for obvious secrets."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSIGNMENT = re.compile(
    r"""(?i)\b(?:password|api[_-]?key|secret)\s*[:=]\s*(['"])(?!\s*(?:$|<|your\b|change\b|replace\b|placeholder\b|example\b|redacted\b|none\b|null\b|test\b))[^'"\r\n]{8,}\1"""
)
PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:RSA |OPENSSH |EC |DSA )?" + r"PRIVATE KEY-----"
)


def main() -> int:
    paths = subprocess.check_output(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    findings: list[str] = []
    for relative in paths:
        path = ROOT / relative
        if not path.is_file() or path.suffix.lower() in {
            ".joblib",
            ".pkl",
            ".mmdb",
            ".png",
            ".jpg",
            ".jpeg",
            ".parquet",
            ".zip",
        }:
            continue
        if path.name != ".env.example" and (
            path.name == ".env"
            or path.suffix.lower() in {".key", ".pem"}
            or relative.startswith("backend/data/external/")
        ):
            findings.append(f"forbidden sensitive path: {relative}")
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for line_number, line in enumerate(content.splitlines(), start=1):
            if ASSIGNMENT.search(line) or PRIVATE_KEY.search(line):
                findings.append(f"possible secret pattern: {relative}:{line_number}")
    if findings:
        print("\n".join(sorted(findings)))
        return 1
    print(f"Secret scan passed: {len(paths)} repository paths inspected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
