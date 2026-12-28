"""Read XCTest results locally. Emit only reviewed identities and diagnostic categories."""
import json
import comparison
from pathlib import Path
import re
import subprocess

from inventory import CANCEL, IMPORT, SAVE, Invalid, SESSIONS, audits, ids, require


def ui_markers(text):
    # Do not print accessibility labels, descriptions, IDs, paths or raw issues.
    comparison.diagnostics(text)
    transitions = (
        r"MKBegin flow=(?:import|preview|rejected|cancel|save)\b|"
        r"MKLaunch flow=(?:import|preview|rejected|cancel|save) stage=(?:requested|returned active=[01])\b|"
        r"MKRoles button=\d{1,3} wrapper=\d{1,3} child=\d{1,3} navigation=\d{1,3} toolbar=\d{1,3} "
        r"sheet=\d{1,3} save=\d{1,3} blocked=[01]\b|"
        r"MKExit unavailable=(?:save|geometry|anchor|wrapper)\b|"
        r"MKStep flow=(?:import|export|first|second|save|saved) "
        r"step=(?:presenter|tapped|dismissible|returned|writable|confirmed|missing) active=[01]\b|"
        r"MKContext flow=(?:import|export|save|saved) files=[01] snapshot=[01] "
        r"windows=\d{1,3} alerts=\d{1,3} bars=\d{1,3} sheets=\d{1,3}\b|"
        r"MKPoll (?:exhausted|ms=\d{1,6} complete=[01] late=[01])\b")
    for marker in list(dict.fromkeys(re.findall(transitions, text)))[:100]:
        print(marker)
    patterns = (
        r"MKSheet flow=(?:import|export|save|saved) scope=(?:all|dismiss|label|identifier|navigation|toolbar|sheet|other|save)"
        r" matches=\d{1,3} enabled=\d{1,3} actionable=\d{1,3}\b",
        r"MKDismiss flow=(?:import|export) label=[01] identifier=[01]\b",
        r"MKSaved settled=[01] confirmed=[01] statuses=\d{1,3}\b",
    )
    for pattern in patterns:
        for marker in dict.fromkeys(re.findall(pattern, text)):
            print(marker)
    audit = (r"MKAudit screen=(preview|rejected|ready|saved) detection=([01]) description=([01]) "
             r"role=(choose|convert|ready|dimensions|size|status|save|discard|none|other)\b")
    for screen, detection, description, role in dict.fromkeys(re.findall(audit, text)):
        categories = [name for flag, name in ((detection, "elementDetection"),
                      (description, "sufficientElementDescription")) if flag == "1"]
        print("Audit issue", screen, ",".join(categories) or "unknown", "role", role)


def diagnostic(text):
    ui_markers(text)
    labels = {
        "accessibility": r"accessibility audit|element.?detection|sufficient.?element.?description",
        "actionability": r"not hittable|hit point|multiple matches|no longer exists|not enabled",
        "dismissal": r"dismissal|dismiss\.tap",
        "export sheet dismissal not unique": r"did not present a unique dismissal control",
        "missing Files save action": r"Missing Files save action",
        "post-save readiness": r"Post-save application controls did not settle",
        "local destination": r"local Files|On My iPhone|navigation title|dedicated local",
        "timeout": r"timeout|timed out",
        "simulator": r"CoreSimulator|failed to boot|simulator device failed|unable to find a destination",
        "service interruption": r"connection (?:interrupted|invalidated)|service exited|remote view.*terminated",
        "foreground": r"MediaKit was not in the foreground",
        "quiescence": r"quiescence|failed to idle|waiting for .* to idle",
        "memory pressure": r"memory warning|memory pressure|jetsam",
        "installation": r"failed to install|install(?:ation)? (?:failed|timed out)|MIInstallerErrorDomain",
        "launch": r"failed to launch|launch(?:ing)? (?:failed|timed out)|FBSOpenApplication",
        "startup termination": r"crashed|process exited|terminated unexpectedly|EXC_BAD_ACCESS",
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
    ui_markers(log)
    # Only fixed strings and small numeric counts from the synthetic UI harness.
    route = r"MKFiles (?:matches=\d{1,3} enabled=\d{1,3} actionable=\d{1,3}|root=(?:eligible|folderRoute)|folder=eligible)\b"
    geometry = (r"MKGeometry r=(?:-1|[0-3]) m=(?:-1|[01]) tag=(?:-1|[1-8]) "
                r"raw=[RGBY?]{4} thumb=(?:none|[RGBY?]{4})\b")
    for pattern in (route, geometry):
        for item in sorted(set(re.findall(pattern, log))):
            print(item)
    diagnostic("\n".join(line for line in log.splitlines() if "error:" in line.lower()))


def read_result(bundle, command, *extra, limit=45):
    result = subprocess.run(["xcrun", "xcresulttool", "get", "test-results", command,
                             "--path", str(bundle), *extra], capture_output=True, timeout=limit)
    require(result.returncode == 0, "xcresulttool unavailable or incomplete bundle")
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "duplicate XCTest evidence key")
        return dict(pairs)
    return json.loads(result.stdout, object_pairs_hook=unique)


def extract(stage, tree, details=None, passed_activities=None):
    expected = ids(stage)
    require(expected, "unknown test partition")
    return exact_cases(expected, tree, details, passed_activities)


def exact_cases(expected, tree, details=None, passed_activities=None):
    seen = {}
    conflicts = []

    def visit(node):
        children = node.get("children", [])
        if node["nodeType"] != "Test Case":
            # A failed suite containing failed tests is ordinary XCTest
            # propagation. Only incompatible states are evidence conflicts.
            leaves = set()
            for child in children:
                leaves.update(visit(child))
            parent = node.get("result")
            if "result" in node and parent != "Passed":
                if parent == "Failed" and "Failed" in leaves:
                    print("Failed XCTest container includes a failed method")
                else:
                    conflicts.append("nonpassing container without matching failed method")
            elif parent == "Passed" and leaves - {"Passed"}:
                conflicts.append("passed container has unsuccessful methods")
            return leaves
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
        elif passed_activities:
            passed_activities(identifier)
        # An embedded retry or conflicting execution is not a second success.
        pending = list(children)
        while pending:
            child = pending.pop()
            require(child.get("nodeType") not in ("Test Case", "Test Case Run", "Repetition"),
                    "repeated test execution")
            if status == "Passed" and (child.get("nodeType") == "Failure Message"
                                       or child.get("result") in ("Failed", "Skipped", "Cancelled", "Expected Failure")):
                conflicts.append("passed method contains failure evidence")
            pending.extend(child.get("children", []))
        return {seen[identity]}

    for node in tree["testNodes"]:
        visit(node)
    for identity in expected:
        print(identity, seen.get(identity, "Missing"))
    for reason in sorted(set(conflicts)):
        print("Evidence conflict", reason)
    require(seen == dict.fromkeys(expected, "Passed"), "missing, skipped or failed XCTest")
    require(not conflicts, "conflicting XCTest container status")
    return sorted(seen)


def collect(stage, tmp, status, payloads=None):
    bundle = tmp / "suite.xcresult"

    requests = 0
    receipt = []
    activity_failures = []

    def bound(identifier):
        path = identifier.removesuffix("()").replace(".", "/")
        matches = [i for i in ids(stage) if path in (i, i.split("/", 1)[1])]
        require(len(matches) == 1, "ambiguous capture")
        return matches[0]

    def capture(identifier, data):
        if payloads is None:
            return
        method = bound(identifier)
        if method in (CANCEL, IMPORT, SAVE):
            require(method not in payloads, "repeated method capture")
            payloads[method] = data
        else:
            require("MK9A[" not in json.dumps(data), "journal in unrelated test")

    def details(identifier):
        nonlocal requests
        if requests >= 5:
            return
        requests += 1
        for kind in ("test-details", "activities"):
            try:
                more = read_result(bundle, kind, "--test-id", identifier, limit=20)
                diagnostic(json.dumps(more))
            except (Invalid, ValueError, subprocess.SubprocessError, OSError) as error:
                print("Diagnostic unavailable", bound(identifier), kind, type(error).__name__)
                continue
            if kind == "activities":
                capture(identifier, more)

    def observations(identifier):
        try:
            # Successful methods may only have emitted activities into the
            # result bundle. Never print the unrestricted activity payload.
            source = read_result(bundle, "activities", "--test-id", identifier, limit=20)
            trace = json.dumps(source)
            ui_markers(trace)
        except (Invalid, ValueError, subprocess.SubprocessError, OSError) as error:
            print("Activity capture unavailable", bound(identifier), type(error).__name__)
            if payloads is not None or comparison.identity(identifier):
                raise Invalid("method activities unavailable") from None
            print("Activity details unavailable")
            return
        capture(identifier, source)
        if comparison.identity(identifier):
            receipt.extend(comparison.activities(identifier, source))
        else:
            require("MK7A[" not in trace, "dismissal evidence in unrelated test")

    def observe_all(identifier):
        # Collect other methods even if one activity envelope is broken.
        try:
            observations(identifier)
        except Invalid as error:
            activity_failures.append(str(error))
            print("Invalid activity capture", bound(identifier), str(error))

    cases = extract(stage, read_result(bundle, "tests"), details, observe_all if stage in SESSIONS else None)
    require(not activity_failures, "incomplete or conflicting method capture")
    check_totals(read_result(bundle, "summary"), status, cases)
    return receipt_record(stage, tmp, cases, receipt)


def check_totals(summary, status, cases):
    require(status == 0 and summary.get("result") == "Passed", "nonzero XCTest exit or conflicting result")
    totals = {"passedTests": len(cases), "totalTestCount": len(cases),
              "failedTests": 0, "skippedTests": 0, "expectedFailures": 0}
    require(all(type(summary.get(k)) is int and summary[k] == v for k, v in totals.items()),
            "XCTest totals disagree with case inventory")
    require(not summary.get("testFailures"), "unexpected failure record")


def receipt_record(stage, tmp, cases, receipt):
    # Pinned source has unhandled, throwing audits inside these exact methods.
    print("Passed", len(cases), "including audit-bearing methods", len(audits(stage)))
    record = {"passed": cases, "audits": audits(stage)}
    if stage in ("sequence", "cancel"):
        log = tmp / "test.log"
        mirror = log.read_text(errors="replace") if log.is_file() else ""
        record["exit"] = comparison.extract(receipt, mirror)
        record["comparison"] = receipt
        record["source"] = {"method": CANCEL, "session": stage, "stream": "activities-v7"}
        print("Verified cancellation route", record["exit"])
    return record
