"""Fail-closed job outputs and cross-runner acceptance. No runner filesystem sharing."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from inventory import Invalid, MODES, NATIVE, TARGETED, audits, check_inventory, ids, portable, require

APP = "54be3f7e20863b4c6e2f50aae1b1330ba3de1565"
TREE = "da8d5882138fca1c9b45c80ef2854faad8bd351b"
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
            and git("show", "-s", "--format=%P", "FETCH_HEAD") == "89ae9e8e2559e7bf7a50f3f6c70fb9f1aa87f792"
            and git("rev-parse", "FETCH_HEAD~1^{tree}") == "088667e774c75b91d4babbe151b8163b54155d3d"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~1") == "f673f45327943d0f0abbd24fd5beed6b18f24711"
            and git("rev-parse", "FETCH_HEAD~2^{tree}") == "256ed1f859be4f67da8045e069552905cef25102"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~2") == "0731b912bc90cd623997a98d67e9b519cc4d0e13"
            and git("rev-parse", "FETCH_HEAD~3^{tree}") == "a1f30f300de9715d541863df6e8157594c9cf953"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~3") == "58d235e8ac2e51a62f9af89ed6a5d1e4fc7749e6"
            and git("rev-parse", "FETCH_HEAD~4^{tree}") == "a0eb6de140c72cb27d70053165db5ee4744cd59a"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~4") == "45412d58a3e59fb004d84005c7f5809ec3ed9b35"
            and git("rev-parse", "FETCH_HEAD~5^{tree}") == "915443dfb91e2f64c3d13496ce8cb64a160fa811"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~5") == "b2ded69cd1421cca7caae90a7b33702735837380"
            and git("rev-parse", "FETCH_HEAD~6^{tree}") == "31cd9afbee537a1ad2781b0ccbf99cc045502256"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~6") == "b165ae7b378f178cbe98c16da12dcc09ae928377"
            and git("rev-parse", "FETCH_HEAD~7^{tree}") == "3c4068ed483d59c432e99aaf99614f1d2c097c3e"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~7") == "a1983b76163b17fb6903a06d11ddd2529ff4ee95"
            and git("rev-parse", "FETCH_HEAD~8^{tree}") == "76cbc15f393f6d369d3c002ad7737ed4304f5e39"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~8") == "363f311ea24015ece28187986df470118a5d22c7"
            and git("rev-parse", "FETCH_HEAD~9^{tree}") == "451ab0a9833afe4fc84568297a48a4a569cd7951"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~9") == "81e3c7fda3281a1c9bb4a41fb6aead2a930b31b4"
            and git("rev-parse", "FETCH_HEAD~10^{tree}") == "238a827164a0163bbe6e3151026230cbed08cc74"
            and git("show", "-s", "--format=%P", "FETCH_HEAD~10") == APP, "CI parent mismatch")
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
