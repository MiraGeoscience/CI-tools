"""Detect new tests in a pull request.

A test is new if a line added to a file matching TEST_FILE_PATTERN (case-insensitive) starts with a
TEST_DEFINITION_PATTERN match (e.g. 'def test_x') that no removed line of the PR has, whitespace
ignored, so reformatted or moved tests don't count.
Outputs 'has-tests' (true/false), 'new-tests' (newline-separated 'file: definition') and 'testable'
(false if every changed file matches NON_TESTABLE_FILE_PATTERN, e.g. CI or docs only).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

DEFAULT_PATTERN = r"(^|/)tests?/|(^|/)test_[^/]*\.py$|_test\.py$"
# Python/Sikuli 'def test…', PHPUnit 'function test…', GoogleTest 'TEST…(Suite, Name'
DEFAULT_DEFINITION_PATTERN = (
    r"^\s*(?:(?:async\s+)?def\s+test\w*|(?:public\s+)?function\s+test\w*"
    r"|(?:TYPED_)?TEST(?:_[FP])?\s*\(\s*\w+\s*,\s*\w+)"
)
# Root dot files and folders (.github/, .pre-commit-config.yaml, .gitignore...), docs, Markdown, lock files, LICENSE
DEFAULT_NON_TESTABLE_PATTERN = r"^\.[^/]+(/|$)|^docs?/|\.(md|rst|lock)$|-lock\.(json|ya?ml)$|^LICENSE"
PER_PAGE = 100


def fetch_files(api_url: str, repository: str, pr_number: str, token: str) -> list[dict]:
    """All PR files, paginated (GitHub caps at 3000)."""
    files: list[dict] = []
    page = 1
    while True:
        request = Request(
            f"{api_url}/repos/{repository}/pulls/{pr_number}/files?per_page={PER_PAGE}&page={page}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urlopen(request, timeout=30) as response:  # noqa: S310 (fixed https API URL)
            batch = json.load(response)
        files.extend(batch)
        if len(batch) < PER_PAGE:
            return files
        page += 1


def new_tests(files: list[dict], pattern: re.Pattern[str], definition: re.Pattern[str]) -> list[str]:
    """'file: definition' for each test definition added, and not removed, in the PR."""
    added: dict[str, str] = {}
    removed: set[str] = set()
    for file in files:
        if not pattern.search(file["filename"]):
            continue
        if file.get("patch") is None:
            if file.get("additions"):
                print(f"::warning::No patch for {file['filename']} (binary or too large), not checked")
            continue
        for line in file["patch"].splitlines():
            sign, match = line[:1], definition.match(line[1:])
            if sign not in ("+", "-") or not match:
                continue
            key = "".join(match.group(0).split())
            if sign == "+":
                added.setdefault(key, f"{file['filename']}: {match.group(0).strip()}")
            else:
                removed.add(key)
    return [name for key, name in added.items() if key not in removed]


def is_testable(files: list[dict], non_testable: re.Pattern[str]) -> bool:
    """True if a changed file does not match the non-testable pattern."""
    return any(not non_testable.search(file["filename"]) for file in files)


def write_output(name: str, value: str) -> None:
    """Append a (multiline-safe) step output to GITHUB_OUTPUT, if set."""
    output = os.environ.get("GITHUB_OUTPUT")
    if not output:
        return
    delimiter = f"EOF_{uuid.uuid4().hex}"
    with open(output, "a", encoding="utf-8") as handle:
        handle.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def write_summary(found: list[str]) -> None:
    """Append the new tests to the job summary (GITHUB_STEP_SUMMARY), if set."""
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    with open(summary, "a", encoding="utf-8") as handle:
        if found:
            handle.write("### New tests\n\n" + "".join(f"- `{name}`\n" for name in found) + "\n")
        else:
            handle.write("### New tests\n\nNo new tests found.\n\n")


def main() -> int:
    """Read the PR files (API or --files-json), detect new tests and write the outputs."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--files-json", type=Path, help="read a saved 'pulls/<n>/files' response (local testing)")
    args = parser.parse_args()

    env = os.environ
    pattern = re.compile(env.get("TEST_FILE_PATTERN") or DEFAULT_PATTERN, re.IGNORECASE)
    definition = re.compile(env.get("TEST_DEFINITION_PATTERN") or DEFAULT_DEFINITION_PATTERN)
    non_testable = re.compile(env.get("NON_TESTABLE_FILE_PATTERN") or DEFAULT_NON_TESTABLE_PATTERN, re.IGNORECASE)
    if args.files_json:
        files = json.loads(args.files_json.read_text(encoding="utf-8"))
    else:
        files = fetch_files(
            env.get("GITHUB_API_URL", "https://api.github.com"),
            env["GITHUB_REPOSITORY"],
            env["PR_NUMBER"],
            env["GITHUB_TOKEN"],
        )

    found = new_tests(files, pattern, definition)
    testable = is_testable(files, non_testable)
    print(f"{len(files)} changed file(s) in the pull request")
    if not testable:
        print("Only non-testable files changed (CI, config, docs)")
    elif found:
        print("New tests:")
        for name in found:
            print(f"  {name}")
    else:
        print("No new tests found")

    write_output("has-tests", "true" if found else "false")
    write_output("new-tests", "\n".join(found))
    write_output("testable", "true" if testable else "false")
    write_summary(found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
