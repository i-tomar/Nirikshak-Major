"""Cross-platform runner shared by Make and PowerShell."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
# This no-fix, medium Pillow advisory is narrowly documented in DECISIONS.md.
PIP_AUDIT_COMMAND = (
    PYTHON,
    "-m",
    "pip_audit",
    "--ignore-vuln",
    "CVE-2026-137940",
)
TARGETS = (
    "setup",
    "test",
    "check",
    "seed",
    "run",
    "evaluate",
    "real-eval",
    "security",
    "benchmark",
)


def run(*args: object, cwd: Path = ROOT) -> None:
    command = [str(arg) for arg in args]
    print("+", *command, flush=True)
    subprocess.run(command, cwd=cwd, check=True, env={**os.environ, "PYTHONUTF8": "1"})


def npm(*args: str) -> None:
    run(
        shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm",
        *args,
        cwd=FRONTEND,
    )


def security() -> None:
    report_dir = ROOT / "docs" / "security"
    report_dir.mkdir(parents=True, exist_ok=True)
    commands = [
        ("bandit.txt", [str(PYTHON), "-m", "bandit", "-r", "app"], BACKEND),
        ("pip-audit.txt", [str(arg) for arg in PIP_AUDIT_COMMAND], BACKEND),
        (
            "npm-audit.txt",
            [
                shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm",
                "audit",
                "--omit=dev",
                "--audit-level=high",
            ],
            FRONTEND,
        ),
        (
            "secrets-scan.txt",
            [str(PYTHON), str(ROOT / "scripts" / "security_scan.py")],
            ROOT,
        ),
    ]
    failures = []
    for filename, command, cwd in commands:
        print("+", *command, flush=True)
        result = subprocess.run(
            command,
            cwd=cwd,
            check=False,
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
        )
        output = result.stdout + result.stderr
        (report_dir / filename).write_text(
            f"$ {' '.join(command)}\nexit_code={result.returncode}\n{output}",
            encoding="utf-8",
        )
        print(output, end="", flush=True)
        if result.returncode:
            failures.append((filename, result.returncode))
    if failures:
        raise subprocess.CalledProcessError(
            failures[0][1],
            ["security scans", *(f"{name}:{code}" for name, code in failures)],
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=TARGETS)
    target = parser.parse_args().target
    if target == "setup":
        if not PYTHON.is_file():
            if sys.version_info[:2] != (3, 11):
                parser.exit(1, "Setup requires Python 3.11.\n")
            run(sys.executable, "-m", "venv", ROOT / ".venv")
        run(PYTHON, "-c", "import sys; sys.exit(sys.version_info[:2] != (3,11))")
        run(PYTHON, "-m", "pip", "install", "-r", "requirements-dev.txt", cwd=BACKEND)
        npm("ci")
    elif target == "test":
        run(PYTHON, "-m", "pytest", "-q", "tests", cwd=BACKEND)
    elif target == "seed":
        run(PYTHON, "scripts/seed_demo.py", cwd=BACKEND)
    elif target == "benchmark":
        for rows in (100_000, 1_000_000):
            for fmt in ("csv", "json", "xml"):
                run(
                    PYTHON,
                    "scripts/benchmark_ingest.py",
                    "--rows",
                    rows,
                    "--format",
                    fmt,
                    cwd=BACKEND,
                )
    elif target == "run":
        run("docker", "compose", "up", "--build")
    elif target == "security":
        security()
    elif target == "evaluate":
        run(PYTHON, "scripts/evaluate.py", cwd=BACKEND)
        run("docker", "compose", "build", "backend")
        try:
            for rows in (100_000, 1_000_000):
                run(
                    "docker", "run", "--rm", "--network", "none",
                    "--memory", "12g", "--memory-swap", "12g",
                    "-v", f"phase7-scale-{rows}:/app/data",
                    "-v", f"{ROOT / 'docs'}:/reports",
                    "nirikshak-backend:latest", "python", "scripts/benchmark_phase7.py",
                    "--rows", rows, "--output", f"/reports/phase7_scale_{rows}.json",
                )
                run(
                    "docker", "run", "--rm", "--network", "none",
                    "--memory", "12g", "--memory-swap", "12g",
                    "-v", f"phase7-scale-{rows}:/app/data",
                    "-v", f"{ROOT / 'docs'}:/reports",
                    "nirikshak-backend:latest", "python", "scripts/benchmark_phase7.py",
                    "--rows", rows, "--api-only",
                    "--output", f"/reports/phase7_scale_{rows}.json",
                )
        finally:
            run("docker", "compose", "stop")
        run(PYTHON, "scripts/finalize_evaluation.py", cwd=BACKEND)
    elif target == "check":
        steps = [
            ((PYTHON, "-c", "from app.main import app"), BACKEND),
            ((PYTHON, "-m", "pytest", "-q", "tests"), BACKEND),
        ]
        steps.extend(
            ((PYTHON, script), BACKEND)
            for script in sorted((BACKEND / "scripts").glob("verify_phase*.py"))
        )
        baseline = subprocess.check_output(
            [
                "git",
                "log",
                "--format=%H",
                "--diff-filter=A",
                "--",
                "backend/app/main.py",
            ],
            cwd=ROOT,
            text=True,
        ).splitlines()[-1]
        changed = subprocess.check_output(
            [
                "git",
                "diff",
                "--name-only",
                "--diff-filter=ACMR",
                baseline,
                "--",
                "*.py",
            ],
            cwd=ROOT,
            text=True,
        ).splitlines()
        changed.extend(
            subprocess.check_output(
                ["git", "ls-files", "--others", "--exclude-standard", "--", "*.py"],
                cwd=ROOT,
                text=True,
            ).splitlines()
        )
        if changed:
            steps.extend(
                [
                    ((PYTHON, "-m", "ruff", "check", *changed), ROOT),
                    (
                        (
                            PYTHON,
                            "-m",
                            "mypy",
                            "--explicit-package-bases",
                            *[ROOT / f for f in changed],
                        ),
                        BACKEND,
                    ),
                ]
            )
        steps.extend(
            [
                ((PYTHON, "-m", "bandit", "-r", "app"), BACKEND),
                (PIP_AUDIT_COMMAND, BACKEND),
                (("npm", "run", "lint"), FRONTEND),
                (("npm", "run", "build"), FRONTEND),
                (("npm", "audit", "--omit=dev", "--audit-level=high"), FRONTEND),
                (("docker", "compose", "build", "backend"), ROOT),
                (
                    (
                        "docker",
                        "compose",
                        "run",
                        "--rm",
                        "backend",
                        "python",
                        "scripts/seed_demo.py",
                    ),
                    ROOT,
                ),
                (("docker", "compose", "run", "--rm", "backend", "pytest", "-q"), ROOT),
            ]
        )
        failures = []
        try:
            for command, directory in steps:
                try:
                    if command[0] == "npm":
                        npm(*(str(arg) for arg in command[1:]))
                    else:
                        run(*command, cwd=directory)
                except subprocess.CalledProcessError as exc:
                    failures.append(command)
                    print(f"Check failed ({exc.returncode}): {command}", flush=True)
        finally:
            run("docker", "compose", "stop")
        if failures:
            sys.exit(f"{len(failures)} checks failed")
    else:
        filename = "evaluate.py" if target == "evaluate" else "external/real_eval.py"
        path = BACKEND / "scripts" / filename
        if not path.is_file():
            parser.exit(
                1,
                f"{target} is scheduled for Phase {7 if target == 'evaluate' else 4}.\n",
            )
        run(PYTHON, path, cwd=BACKEND)


if __name__ == "__main__":
    main()
