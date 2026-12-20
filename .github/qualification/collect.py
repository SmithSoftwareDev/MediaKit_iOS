"""Summarize a local XCTest bundle without emitting raw logs or accessibility data."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

root = Path(os.environ["RUNNER_TEMP"])
ui = Path("MediaKitUITests/MediaKitUITests.swift")
source = ui.read_text().splitlines()
expected = {
    name for path in Path().glob("MediaKit*Tests/*Tests.swift")
    for name in re.findall(r"func (test\w+)\(", path.read_text())
}
# The supplemental trace appends two methods in a disposable checkout.
# Always enforce the complete original inventory for the qualification pass.
if sys.argv[1] != "probe" and len(expected) != 21:
    sys.exit("Unexpected XCTest inventory")


def read_result(bundle, command, *args):
    result = subprocess.run(
        ["xcrun", "xcresulttool", "get", "test-results", command,
         "--path", str(root / (bundle + ".xcresult")), *args],
        capture_output=True, text=True, timeout=45)
    if result.returncode:
        return {}
    return json.loads(result.stdout)


def cases(bundle):
    nodes = list(read_result(bundle, "tests").get("testNodes", []))
    while nodes:
        node = nodes.pop()
        if node.get("nodeType") == "Test Case":
            yield node
        else:
            nodes.extend(node.get("children", []))


def findings(text):
    # Only publish matching lines of the already-reviewed test source and
    # fixed categories. XCTest error messages can include full view trees.
    reasons = {
        "not-found": r"no matches|does not exist|not found",
        "ambiguous": r"multiple matches|multiple matching|more than one match",
        "assertion": r"XCTAssert\w* failed|XCTFail",
        "audit": r"accessibility audit|accessibility issue|audit failed",
        "elementDetection": r"element.?detection|possible element|not accessible",
        "sufficientElementDescription": r"sufficient.?element.?description|missing label|insufficient description",
        "missing-description": r"missing accessibility label|description is missing|no description",
        "timeout": r"timed out|timeout exceeded",
    }
    return sorted(key for key, pattern in reasons.items() if re.search(pattern, text, re.I))


def assertions(text):
    hits = set()
    for location in re.finditer(r"MediaKitUITests\.swift(?::|#(?:Ending|Starting)LineNumber=)(\d+)", text):
        n = int(location[1])
        if 1 <= n <= len(source):
            line = source[n - 1].strip()
            if line.startswith(("XCTAssert", "XCTFail", "try app.performAccessibilityAudit")):
                hits.add(f"MediaKitUITests.swift:{n} {line}")
    return sorted(hits)


def report():
    build = (root / "suite.log").read_text(errors="replace")
    tests, issues = {}, {}
    for case in cases("suite"):
        match = re.search(r"\btest\w+", case["name"])
        if not match or match[0] not in expected or match[0] in tests:
            sys.exit("Unexpected or duplicate native test identity")
        name = match[0]
        status = case["result"]
        tests[name] = status if status in {"Passed", "Failed", "Skipped"} else "Unknown"
        if status == "Passed":
            continue
        details = json.dumps(case)
        if case.get("nodeIdentifier"):
            details += json.dumps(read_result(
                "suite", "test-details", "--test-id", case["nodeIdentifier"]))
        details += "\n".join(line for line in build.splitlines() if name in line and "error:" in line)
        issues[name] = {"source": assertions(details), "categories": findings(details)}
    for name in expected - tests.keys():
        tests[name] = "Missing"
    errors = "\n".join(line for line in build.splitlines() if "error:" in line)
    summary = json.dumps(read_result("suite", "summary").get("testFailures", []))
    result = {
        "tests": tests, "issues": issues, "source": assertions(errors + summary),
        "categories": findings(errors + summary),
        "build_errors": sorted(set(re.findall(r"\b\w+\.swift:\d+:\d+(?=: error:)", errors)))[:15],
        "xcodebuild": int(sys.argv[1]),
    }
    (root / "results.json").write_text(json.dumps(result, sort_keys=True))
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["xcodebuild"] or set(tests.values()) != {"Passed"}:
        sys.exit(1)


def probe():
    text = (root / "probe.log").read_text(errors="replace")
    for case in cases("probe"):
        if case.get("nodeIdentifier"):
            text += json.dumps(read_result(
                "probe", "activities", "--test-id", case["nodeIdentifier"]))
    # No arbitrary element identifiers, values or descriptions.
    ids = r"(?:chooseImage|readOnly|preview|outputDimensions|rejected|reason|other)"
    labels = r"(?:preview|outputDimensions|rejected|reason|readOnly|empty|source|unsupported|reading)"
    pattern = (r"MKTrace-((?:HEIC|PNG)-(?:wait-(?:found|missing)|"
               + ids + r"-matches\d-texts\d|" + ids + r"-(?:nontext|text)-(?:contains|exact)-" + labels
               + r"|audit-(?:elementDetection|sufficientElementDescription)-" + ids
               + r"-(?:image|label|button|text|description|element|unknown)))-EndTrace")
    trace = sorted(set(re.findall(pattern, text)))
    (root / "trace.json").write_text(json.dumps(trace))
    print(json.dumps(trace, indent=2))


if sys.argv[1] == "probe":
    probe()
else:
    report()
