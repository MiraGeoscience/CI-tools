"""Detect tests added by a pull request: test definitions or assertions in test files added more often
than removed, so moved, renamed or edited tests don't count. Reads the 'pulls/<n>/files' items (one
JSON per line) from the file given as argument."""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

DEFAULT_TEST_FILE_PATTERN = r"(^|/)(test|[^/]*tests)/|(^|/)test_[^/]*\.py$|_test\.\w+$"
# Root dot files and folders (.github/, .pre-commit-config.yaml...), docs, LICENSE, Pixi/pyproject/conda/
# CMake/Composer/.csproj config, Markdown, lock files
DEFAULT_NON_TESTABLE_PATTERN = (
    r"^\.[^/]+(/|$)|^docs?/|^LICENSE"
    r"|(^|/)((pixi|pyproject)\.toml|environment\.ya?ml|CMakeLists\.txt|composer\.json)$"
    r"|\.(md|rst|lock|csproj)$|-lock\.(json|ya?ml)$"
)
DEFINITIONS = [
    r"(?:async\s+)?def\s+test\w*",  # Python
    r"(?:public\s+)?function\s+test\w*",  # PHPUnit
    r"(?:TYPED_)?TEST(?:_[FP])?\s*\(\s*\w+\s*,\s*\w+",  # GoogleTest 'TEST…(Suite, Name'
    r"(?:TEST_CASE|SCENARIO)\s*\(\s*\"[^\"]*\"",  # Catch2 'TEST_CASE("name"'
    r"\[(?:Test|TestCase|TestCaseSource|TestMethod|DataTestMethod|Fact|Theory)\b",  # NUnit, MSTest, xUnit
]
ASSERTIONS = [
    r"(?<![\w.])assert\b",  # Python, C/C++
    r"(?:->|::|\.)assert\w*\s*\(",  # PHPUnit '->assert…(', 'self::assert…(', unittest/mock '.assert…('
    r"(?<![\w.])(?:ASSERT|EXPECT)_\w+\s*\(",  # GoogleTest
    r"(?<![\w.])(?:REQUIRE|CHECK)\w*\s*\(",  # Catch2 'REQUIRE(', 'CHECK_FALSE('...
    r"(?<![\w.])\w*Assert\.\w+",  # NUnit, MSTest, xUnit
]
DEFINITION = re.compile(r"^\s*(?:" + "|".join(DEFINITIONS) + ")")
ASSERTION = re.compile(r"^(?!\s*(?:#|//|/?\*)).*?(?:" + "|".join(ASSERTIONS) + ")")  # not in a comment


def new_tests(files: list[dict], test_file: re.Pattern[str]) -> list[str]:
    """'file: line' for each test definition or assertion added more often than removed."""
    added: list[tuple[str, str]] = []
    net: Counter[str] = Counter()
    for file in files:
        if not test_file.search(file["filename"]):
            continue
        if file.get("patch") is None:
            if file.get("additions"):
                print(f"::warning::No patch for {file['filename']} (binary or too large), not checked")
            continue
        replaced: list[str] = []  # definitions removed in the current block of changed lines
        for line in file["patch"].splitlines():
            sign, text = line[:1], line[1:]
            if sign not in ("+", "-"):
                replaced = []
                continue
            if match := DEFINITION.match(text):
                key = "".join(match.group(0).split())  # whitespace ignored, so reformatted tests net zero
                if sign == "-":
                    replaced.append(key)
                elif replaced:
                    key = replaced.pop(0)  # renamed in place, so nets zero with the removed one
            elif ASSERTION.match(text):
                key = "assert"  # one key, so edited or swapped assertions net zero
            else:
                continue
            net[key] += 1 if sign == "+" else -1
            if sign == "+":
                added.append((key, f"{file['filename']}: {text.strip()}"))
    found = []
    for key, name in added:
        if net[key] > 0:
            net[key] -= 1
            found.append(name)
    return found


def append(variable: str, text: str) -> None:
    """Append text to the file named by an environment variable (GITHUB_OUTPUT...), if set."""
    if path := os.environ.get(variable):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def main() -> None:
    files = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()]
    env = os.environ
    test_file = re.compile(env.get("TEST_FILE_PATTERN") or DEFAULT_TEST_FILE_PATTERN, re.IGNORECASE)
    non_testable = re.compile(env.get("NON_TESTABLE_FILE_PATTERN") or DEFAULT_NON_TESTABLE_PATTERN, re.IGNORECASE)

    found = new_tests(files, test_file)
    testable = any(not non_testable.search(file["filename"]) for file in files)
    print(f"{len(files)} changed file(s) in the pull request")
    if not testable:
        summary = "Only non-testable files changed (CI, config, docs)."
        print(f"::notice::{summary}")
    elif found:
        summary = "".join(f"- `{name}`\n" for name in found)
        print(f"New tests:\n{summary}")
    else:
        summary = "No new tests found."
        print(summary)

    append("GITHUB_STEP_SUMMARY", f"### New tests\n\n{summary}\n\n")
    append("GITHUB_OUTPUT", f"has-tests={str(bool(found)).lower()}\ntestable={str(testable).lower()}\n")


if __name__ == "__main__":
    main()
