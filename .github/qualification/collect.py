"""Read XCTest results locally. Emit only reviewed identities and diagnostic categories."""
import json
from pathlib import Path
import re
import subprocess

from inventory import Invalid, audits, ids, require


def diagnostic(text):
    labels = {
        "accessibility": r"accessibility audit|element.?detection|sufficient.?element.?description",
        "actionability": r"not hittable|hit point|multiple matches|no longer exists|not enabled",
        "dismissal": r"dismissal|dismiss\.tap",
        "export sheet dismissal not unique": r"did not present a unique dismissal control",
        "missing Files save action": r"Missing Files save action",
        "local destination": r"local Files|On My iPhone|navigation title|dedicated local",
        "timeout": r"timeout|timed out",
        "simulator": r"CoreSimulator|failed to boot|simulator device failed|unable to find a destination",
        "installation": r"failed to install|failed to launch",
        "compilation": r"SwiftCompile failed|compile command failed|cannot find .* in scope",
        "image": r"orientation|ImageIO|decode|encode|integrity|validation",
    }
    categories = [name for name, pattern in labels.items() if re.search(pattern, text, re.I)]
    if categories:
        print("Categories", ", ".join(categories))
    for file, line in sorted(set(re.findall(r"\b([A-Za-z]\w*\.swift):(\d{1,5})", text))):
        if any((Path(folder) / file).is_file() for folder in ("MediaKit", "MediaKitTests", "MediaKitUITests")):
            print("Source", file, line)


def log_hints(log):
    # Only fixed strings and small numeric counts from the synthetic UI harness.
    route = r"MKFiles (?:matches=\d{1,3} enabled=\d{1,3} actionable=\d{1,3}|root=(?:eligible|folderRoute)|folder=eligible)\b"
    geometry = (r"MKGeometry r=(?:-1|[0-3]) m=(?:-1|[01]) tag=(?:-1|[1-8]) "
                r"raw=[RGBY?]{4} thumb=(?:none|[RGBY?]{4})\b")
    for pattern in (route, geometry):
        for item in sorted(set(re.findall(pattern, log))):
            print(item)
    diagnostic("\n".join(line for line in log.splitlines() if "error:" in line.lower()))


def read_result(bundle, command, *extra):
    result = subprocess.run(["xcrun", "xcresulttool", "get", "test-results", command,
                             "--path", str(bundle), *extra], capture_output=True, timeout=45)
    require(result.returncode == 0, "xcresulttool unavailable or incomplete bundle")
    return json.loads(result.stdout)


def extract(stage, tree, details=None):
    expected = ids(stage)
    seen = {}
    conflict = False
    todo = list(tree["testNodes"])
    while todo:
        node = todo.pop()
        children = node.get("children", [])
        if node["nodeType"] != "Test Case":
            if node.get("result") in ("Failed", "Skipped", "Cancelled", "Expected Failure"):
                conflict = True
            todo.extend(children)
            continue
        # Xcode can omit the module in the identifier. Never match a method
        # substring or silently count a pass from another class or target.
        name = node["name"].removesuffix("()")
        identifier = node.get("nodeIdentifier", "")
        path = identifier.removesuffix("()").replace(".", "/")
        matches = [i for i in expected if i.endswith("/" + name)
                   and path in (i, i.split("/", 1)[1])]
        require(len(matches) == 1, "unexpected or ambiguous XCTest identity")
        identity, = matches
        require(identity not in seen, "duplicate XCTest identity")
        status = node.get("result")
        seen[identity] = status if status in ("Passed", "Skipped", "Failed") else "Unknown"
        if status != "Passed":
            print("Unsuccessful", identity)
            diagnostic(json.dumps(node))
            if details:
                details(identifier)
        # An embedded retry or conflicting execution is not a second success.
        require(not any(c.get("nodeType") in ("Test Case", "Test Case Run", "Repetition")
                        for c in children), "repeated test execution")
    for identity in expected:
        print(identity, seen.get(identity, "Missing"))
    require(not conflict, "conflicting XCTest container status")
    require(seen == dict.fromkeys(expected, "Passed"), "missing, skipped or failed XCTest")
    return sorted(seen)


def collect(stage, tmp, status):
    bundle = tmp / "suite.xcresult"

    requests = 0

    def details(identifier):
        nonlocal requests
        if requests >= 3:
            return
        requests += 1
        try:
            more = read_result(bundle, "test-details", "--test-id", identifier)
            diagnostic(json.dumps(more))
        except (Invalid, ValueError, subprocess.SubprocessError):
            print("Test details unavailable")

    cases = extract(stage, read_result(bundle, "tests"), details)
    summary = read_result(bundle, "summary")
    require(status == 0 and summary.get("result") == "Passed", "nonzero XCTest exit or conflicting result")
    totals = {"passedTests": len(cases), "totalTestCount": len(cases),
              "failedTests": 0, "skippedTests": 0, "expectedFailures": 0}
    require(all(type(summary.get(k)) is int and summary[k] == v for k, v in totals.items()),
            "XCTest totals disagree with case inventory")
    require(not summary.get("testFailures"), "unexpected failure record")
    # Pinned source has unhandled, throwing audits inside these exact methods.
    print("Passed", len(cases), "including audit-bearing methods", len(audits(stage)))
    return {"passed": cases, "audits": audits(stage)}
