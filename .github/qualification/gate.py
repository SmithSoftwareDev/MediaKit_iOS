"""Fail-closed job outputs and cross-runner acceptance. No runner filesystem sharing."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from inventory import Invalid, MODES, NATIVE, TARGETED, audits, check_inventory, ids, portable, require

APP = "fabaa3ee8cf953be14b678cc44a8e61f43489505"
TREE = "f6127697729b9214a72327867a485e1e90fa3802"
# A targeted receipt is deliberately ineligible for consolidated acceptance.
JOBS = ("portable", *NATIVE)
STEPS = {
    "portable": ("pinned", "swift"),
    "unit": ("pinned", "tools", "build", "tests"),
    "ui": ("pinned", "tools", "build", "tests"),
    "files": ("pinned", "tools", "build", "prepare", "tests", "verify"),
}
STEPS[TARGETED] = STEPS["files"]


def decode(text):
    def unique(pairs):
        require(len(set(k for k, _ in pairs)) == len(pairs), "duplicate evidence key")
        return dict(pairs)
    return json.loads(text, object_pairs_hook=unique)


def context():
    def git(*args):
        return subprocess.check_output(["git", *args], text=True, stderr=subprocess.DEVNULL).strip()

    e = os.environ
    require(e["APP_COMMIT"] == APP == git("rev-parse", "HEAD")
            and e["APP_TREE"] == TREE == git("rev-parse", "HEAD^{tree}"), "source mismatch")
    require(git("rev-parse", "FETCH_HEAD") == e["GITHUB_SHA"]
            and git("show", "-s", "--format=%P", "FETCH_HEAD") == APP
            and git("show", "-s", "--format=%P", APP) == "09ce4e258a88b81981395f33c057558ecb33d50c"
            and git("rev-parse", "HEAD~1^{tree}") == "b8e128f060a805feefbea2a0cd58101540662c87"
            and git("rev-parse", "HEAD~2") == "7e2535f9b3b2406cb363ad8438b9dd9982afb88a"
            and git("rev-parse", "HEAD~3") == "bb29fbb2d190899c9d610b8aa1e6890b77bd59f7"
            and git("rev-parse", "HEAD~3^{tree}") == "dd5f4c8cdd01ec014655b186750cfd3bf169c93c"
            and git("rev-parse", "HEAD~4") == "95ffb0d7658fbf7e65ffd51f42661ec7ff399e72"
            and git("rev-parse", "HEAD~5") == "b9c7fb220465f6e6fa55cd10e62ef2b4eae20d3c"
            and git("rev-parse", "HEAD~5^{tree}") == "fc2fb33532ef44bb02407822866d14398248941e"
            and git("rev-parse", "HEAD~16") == "54be3f7e20863b4c6e2f50aae1b1330ba3de1565"
            and git("rev-parse", "HEAD~16^{tree}") == "da8d5882138fca1c9b45c80ef2854faad8bd351b",
            "CI parent mismatch")
    require(e["GITHUB_REF"] == "refs/heads/qualification/phase-3r-cancel-54be3f7e2086-ci16-r2"
            and e["GITHUB_EVENT_NAME"] == "push" and e["GITHUB_REPOSITORY"] == "SmithSoftwareDev/MediaKit_iOS",
            "wrong cancellation event")
    require(e["GITHUB_RUN_ATTEMPT"] == "1" and e["GITHUB_RUN_ID"].isdigit(), "unsupported attempt")
    require(not git("status", "--porcelain", "--untracked-files=no"), "tracked source changed")
    check_inventory()
    return {"app": APP, "tree": TREE, "ci": e["GITHUB_SHA"], "run": e["GITHUB_RUN_ID"], "attempt": "1"}


def fields(value, keys):
    require(type(value) is dict and set(value) == set(keys), "missing or extra evidence fields")


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"\d+(?:\.\d+){1,3}", value), "invalid tool version")
    return tuple(map(int, value.split(".")))


def validate(job, record, scope):
    fields(record, ("scope", "job", "steps", "result"))
    require(record["scope"] == scope and record["job"] == job, "wrong candidate, workflow run or job")
    require(record["steps"] == dict.fromkeys(STEPS[job], "success"), "incomplete prerequisites")
    result = record["result"]
    if job == "portable":
        fields(result, ("swift", "runs"))
        require(version(result["swift"]) >= (6, 0), "unsupported Swift")
        expected = {mode+"-"+group: portable(group) for mode in MODES for group in ("core", "subset")}
        require(result["runs"] == expected, "incomplete Linux test inventory")
        return
    fields(result, ("cases", "tools", "exports") if job in ("files", TARGETED) else ("cases", "tools"))
    require(result["cases"] == {"passed": ids(job), "audits": audits(job)}, "test or audit evidence mismatch")
    validate_tools(result["tools"])
    if job in ("files", TARGETED):
        validate_exports(result["exports"])


def validate_tools(tools):
    fields(tools, ("Xcode", "build", "Swift", "iOS_sdk", "simulator_sdk", "simulator", "runtime"))
    sdk = version(tools["simulator_sdk"])
    require(version(tools["Xcode"]) >= (26, 5) and version(tools["Swift"]) >= (6, 0)
            and sdk == version(tools["iOS_sdk"]) and sdk >= (26, 5)
            and (18, 0) <= version(tools["runtime"])[:2] <= sdk[:2]
            and re.fullmatch(r"[A-Za-z0-9]+", tools["build"])
            and re.fullmatch(r"iPhone (Air|[0-9]+[a-z]?(?: Pro| Plus| Pro Max)?)", tools["simulator"]),
            "invalid simulator toolchain")


def validate_exports(proof):
    fields(proof, ("distinct", "reopened", "equal", "original", "pixels", "size", "location"))
    require(all(type(proof[k]) is int and proof[k] == 2 for k in ("distinct", "reopened"))
            and all(proof[k] is True for k in ("equal", "original", "pixels"))
            and type(proof["size"]) is int and 0 < proof["size"] <= 1048576
            and proof["location"] in ("root", "folder"), "incomplete local export evidence")


def prerequisites(job, steps):
    for key in STEPS[job]:
        step = steps.get(key, {})
        require(step.get("outcome") == step.get("conclusion") == "success", "prerequisite failed or missing")
    return dict.fromkeys(STEPS[job], "success")


def emit(job, scope):
    statuses = prerequisites(job, decode(os.environ["STEPS_JSON"]))
    root = Path(os.environ["RUNNER_TEMP"])

    def read(name):
        return decode((root / (name + ".json")).read_text())

    if job == "portable":
        result = read("portable")
    else:
        tools = read("tools")
        keys = ("Xcode", "build", "Swift", "iOS_sdk", "simulator_sdk", "simulator", "runtime")
        result = {"tools": {k: tools[k] for k in keys}, "cases": read("cases")}
        if job in ("files", TARGETED):
            result["exports"] = read("exports")
    record = {"scope": scope, "job": job, "steps": statuses, "result": result}
    validate(job, record, scope)
    if job == TARGETED:
        print("Targeted evidence only. Consolidated qualification is outstanding.")
        print("~~~json")
        print(json.dumps(record, sort_keys=True))
        print("~~~")
        return
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("evidence=" + json.dumps(record, separators=(",", ":")), file=out)


def aggregate(needs, scope):
    fields(needs, JOBS)
    seen = []
    audited = []
    verified = {}
    for job in JOBS:
        value = needs[job]
        require(value.get("result") == "success", "failed, skipped or cancelled job")
        fields(value["outputs"], ("evidence",))
        record = decode(value["outputs"]["evidence"])
        validate(job, record, scope)
        result = record["result"]
        verified[job] = result
        if job in NATIVE:
            seen.extend(result["cases"]["passed"])
            audited.extend(result["cases"]["audits"])
    require(len(seen) == len(set(seen)) == 50 and len(audited) == len(set(audited)) == 4,
            "non-disjoint or incomplete native inventory")
    return {"scope": scope, "results": verified}


def main():
    scope = context()
    job = os.environ["GITHUB_JOB"]
    if job == "accept":
        needs = decode(os.environ["NEEDS_JSON"])
        for name in JOBS:
            status = needs.get(name, {}).get("result")
            print(name, status if status in ("success", "failure", "skipped", "cancelled") else "missing")
        proof = aggregate(needs, scope)
        print("Verified 50 distinct XCTest methods, four audits, two local JPEGs and both portable configurations.")
        print("~~~json")
        print(json.dumps(proof, sort_keys=True))
        print("~~~")
    else:
        emit(job, scope)
        print("Validated evidence", job)


if __name__ == "__main__":
    try:
        main()
    except Invalid as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Incomplete evidence " + type(error).__name__) from None
