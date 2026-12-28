"""Run the normal vulnerability audit with one tightly controlled exception."""

from __future__ import annotations

import datetime as dt
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ADVISORY_IDS = {"CVE-2026-137940", "GHSA-rr9w-vmjp-9cg9"}
EXCEPTION_EXPIRY = dt.date(2027, 1, 31)
# Only the known, installed 13.0.0 release is covered; earlier releases are not.
EXCEPTION_VERSION = "13.0.0"


def source_reference_blockers(root: Path = ROOT) -> list[str]:
    """Conservatively check application and installed Python source for the
    affected API. Missing source fails closed. Pillow itself implements the API
    and is intentionally excluded, but every other installed package is checked.
    """
    blockers: list[str] = []

    def inspect(path: Path, label: str) -> None:
        try:
            if "ImageMath" in path.read_text(encoding="utf-8", errors="replace"):
                blockers.append(label)
        except OSError:
            blockers.append(f"{label} (source unavailable)")

    for path in (root / "src").rglob("*.py"):
        inspect(path, str(path.relative_to(root)))
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"]
        if name.casefold() == "pillow":
            continue
        if dist.files is None:
            blockers.append(f"{name} (file manifest unavailable)")
            continue
        for file in dist.files:
            if file.suffix == ".py":
                inspect(file.locate(), f"{name}: {file}")
    return blockers


def exception_candidate(package: dict, vulnerability: dict, today: dt.date) -> bool:
    """Do not exempt any other package, version, advisory, or available fix."""
    ids = {vulnerability["id"], *vulnerability.get("aliases", [])}
    return (
        package["name"].casefold() == "pillow"
        and package["version"] == EXCEPTION_VERSION
        and bool(ids & ADVISORY_IDS)
        and not vulnerability.get("fix_versions")
        and today <= EXCEPTION_EXPIRY
    )


def main() -> int:
    # Always run the complete, unfiltered audit. The finding stays visible
    # in the build log; only the exit decision has a scoped exception.
    result = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--progress-spinner", "off", "--format", "json"],
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    try:
        report = json.loads(result.stdout)
        findings = [
            (package, vulnerability)
            for package in report["dependencies"]
            for vulnerability in package.get("vulns", [])
        ]
    except (TypeError, ValueError, KeyError):
        print("Dependency audit did not produce a valid report.", file=sys.stderr)
        return 1
    if result.returncode not in (0, 1) or (result.returncode != 0 and not findings):
        print("Dependency audit failed unexpectedly.", file=sys.stderr)
        return 1

    today = dt.datetime.now(dt.UTC).date()
    blockers = None
    unaccepted = 0
    for package, vulnerability in findings:
        label = f"{package['name']} {package['version']}: {vulnerability['id']}"
        if exception_candidate(package, vulnerability, today):
            if blockers is None:
                blockers = source_reference_blockers()
            if not blockers:
                print(
                    f"TEMPORARY EXCEPTION: {label}; no affected API references in "
                    f"application or installed dependency source. Expires {EXCEPTION_EXPIRY}."
                )
                continue
            print("Temporary exception denied; affected API reference or missing source:", *blockers, sep="\n  ")
        print(f"UNRESOLVED: {label}; fixes: {', '.join(vulnerability.get('fix_versions', [])) or 'none reported'}")
        unaccepted += 1
    print(f"Dependency audit: {len(findings)} findings, {unaccepted} unresolved.")
    return 1 if unaccepted else 0


if __name__ == "__main__":
    raise SystemExit(main())
