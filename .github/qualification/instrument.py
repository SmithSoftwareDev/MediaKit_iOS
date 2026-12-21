from pathlib import Path
import hashlib
target = Path("MediaKitUITests/MediaKitUITests.swift")
if hashlib.sha256(target.read_bytes()).hexdigest() != "064c9d142babe8a82aed7cc14b844f895ca286c4c4a119dd4b58aac67553757f":
    raise SystemExit("Unexpected test input")
text = target.read_text()
points = {
    89: ("dismiss.tap()", "dismiss"),
    127: ("if !local.waitForExistence", "initial"),
    143: ("guard local.waitForExistence", "destination"),
}
result = []
for n, line in enumerate(text.splitlines(), 1):
    if n in points:
        expected, phase = points[n]
        if not line.strip().startswith(expected):
            raise SystemExit("Probe line mismatch")
        result.append('    observe(app, "' + phase + '")')
        if phase in ("dismiss", "destination"):
            result.append('    observe(app, "' + phase + 'Later")')
    result.append(line)
target.write_text("\n".join(result) + "\n" + Path(__file__).with_name("observe.swift").read_text())
