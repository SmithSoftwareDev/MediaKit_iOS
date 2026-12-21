"""Summarize the exact simulator suite. Never publish a raw log, issue text or image."""
import collections
import json
import os
from pathlib import Path
import re
import subprocess
import sys

root = Path(os.environ["RUNNER_TEMP"])
files = list(Path().glob("MediaKit*Tests/*Tests.swift"))
sources = {p.name: p.read_text().splitlines() for p in files}
expected = {}
for path in files:
    for name in re.findall(r"func (test\w+)\(", path.read_text()):
        if name in expected:
            sys.exit("Ambiguous XCTest identity")
        expected[name] = path.stem
if len(expected) != 50:
    sys.exit("Unexpected test inventory")


focus = {"testConvertVerifyOpenExporterCancelAndDiscard", "testSaveTwoLocalCopiesThroughFiles"}
expected = {name: expected[name] for name in focus}


def result(command, *args):
    raw = subprocess.run(
        ["xcrun", "xcresulttool", "get", "test-results", command,
         "--path", str(root / "suite.xcresult"), *args],
        capture_output=True, text=True, timeout=45)
    return {} if raw.returncode else json.loads(raw.stdout)


def failure(text):
    # Report the reviewed assertion itself, never its runtime values.
    for source, number in sorted(set(re.findall(r"(\w+Tests\.swift):(\d+)", text))):
        lines = sources.get(source, [])
        if 1 <= int(number) <= len(lines):
            line = lines[int(number) - 1].strip()
            assertion = line if line.startswith(("XCT", "try app.performAccessibilityAudit")) else ""
            print(f"  {source}:{number} {assertion}")
    keywords = {
        "unhittable": "not hittable|not hit.testable|failed to get matching snapshot|no hittable|hit point|unable to find.*point",
        "disabled": "disabled|not enabled",
        "stale": "no longer exists|stale|not currently in view",
        "ambiguous": "multiple matching|multiple matches",
        "missing": "no matches|does not exist",
        "audit": "accessibility audit|element.?detection|sufficient.?element.?description",
        "timeout": "timeout exceeded|timed out",
        "inspection": "invalidSource|InspectionError|unsupportedColorSpace|uncertain",
        "codec": "ConversionError|decode|encode|render|validation",
        "orientation": "unknownOrientation|orientation",
        "local Files": "On My iPhone|local Files|Files did not|Files save action",
    }
    print("  Categories", [key for key, regex in keywords.items() if re.search(regex, text, re.I)])


print("~~~text")
log = (root / "suite.log").read_text(errors="replace")
# Only strings formed from the probe's closed vocabulary and small counts.
vocab = set(re.findall(r'"[a-zA-Z]+"', Path(__file__).with_name("observe.swift").read_text()))
tokens = {s.strip('"') for s in vocab} | set(
    "dismiss dismissLater initial destination destinationLater localBar keyboards alerts sheets true false".split())
for trace in re.findall(r"MKAX ([a-zA-Z0-9= .,]{1,680}) endAX", log):
    if all(t in tokens or (t.isdigit() and len(t) <= 3) for t in re.findall(r"[a-zA-Z0-9]+", trace)):
        print(trace)
errors = [line for line in log.splitlines() if "error:" in line]
for line in errors:
    match = re.search(r"(\w+\.swift:\d+:\d+): error: (.*)", line)
    if match and "XCTAssert" not in match[2] and "Test Case" not in match[2]:
        # Limit compiler diagnostics to checked-in basenames and language symbols.
        print(match[1], re.sub(r"/\S+|\S+@\S+", "[redacted]", match[2])[:180])
seen = {}
nodes = list(result("tests").get("testNodes", []))
while nodes:
    node = nodes.pop()
    if node.get("nodeType") != "Test Case":
        nodes.extend(node.get("children", []))
        continue
    match = re.search(r"\btest\w+", node["name"])
    if not match or match[0] not in expected or match[0] in seen:
        sys.exit("Unexpected or duplicate XCTest method")
    name = match[0]
    identifier = node.get("nodeIdentifier", "")
    if identifier and "/" in identifier and expected[name] not in identifier:
        sys.exit("Unexpected XCTest suite")
    status = node["result"]
    seen[name] = status if status in ("Passed", "Failed", "Skipped") else "Unknown"
    if status != "Passed":
        print("Failure", expected[name] + "/" + name)
        details = json.dumps(node)
        if identifier:
            details += json.dumps(result("test-details", "--test-id", identifier))
        failure(details + "\n".join(line for line in errors if name in line))
for name, suite in sorted(expected.items()):
    print(suite + "/" + name, seen.get(name, "Missing"))
print("Outcomes", dict(collections.Counter(seen.values())))
print("xcodebuild exit", int(sys.argv[1]))
print("~~~")
if int(sys.argv[1]) or set(seen) != set(expected) or set(seen.values()) != {"Passed"}:
    sys.exit("Both targeted exporter tests must execute and pass")
