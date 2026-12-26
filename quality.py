"""Local test evidence. Never persist command lines, output or test names."""
import re

ANSI = re.compile(r"\x1b\[[0-9;]*m")
PYTEST = re.compile(r"(?:\d+ (?:passed|failed|skipped|errors?|warnings?|xfailed|xpassed|deselected),? )+in [\d.]+s(?: \([\d:]+\))?")
NUNIT = re.compile(r"Passed:\s*(\d+),\s*Failed:\s*(\d+),\s*(?:Inconclusive:\s*(\d+),\s*)?Skipped:\s*(\d+)")
DOTNET = re.compile(r"Failed:\s*(\d+),\s*Passed:\s*(\d+),\s*Skipped:\s*(\d+)")


def summary(command, output):
    runner = re.search(r"""(?i)(?:^|[\\/\s'"])(pytest|dotnet\s+test|nunit3?-console|unity|vitest|jest)(?:\.exe)?(?=[\s'"]|$)""", command)
    if not runner:
        return
    tool = runner[1].lower()
    lines = ANSI.sub("", output).splitlines()
    if tool.startswith(("dotnet", "unity", "nunit")):
        totals = []
        for line in lines:
            if match := DOTNET.search(line):
                totals.append((int(match[2]), int(match[1]), int(match[3])))
            elif match := NUNIT.search(line):
                totals.append((int(match[1]), int(match[2]), int(match[4]) + int(match[3] or 0)))
        return tuple(map(sum, zip(*totals))) if totals else None
    for line in reversed(lines):
        line = line.strip(" =\t")
        if tool == "pytest" and PYTEST.fullmatch(line):
            counts = {k: int(n) for n, k in re.findall(r"(\d+) (\w+)", line)}
            return (counts.get("passed", 0), counts.get("failed", 0) + counts.get("error", 0)
                    + counts.get("errors", 0), counts.get("skipped", 0) + counts.get("xfailed", 0))
        if tool in ("jest", "vitest") and re.match(r"Tests:?\s+\d+", line):
            counts = {k: int(n) for n, k in re.findall(r"(\d+) (\w+)", line)}
            if counts.keys() & {"passed", "failed", "skipped"}:
                return tuple(counts.get(k, 0) for k in ("passed", "failed", "skipped"))


def observe(turn, item, status, key):
    if item["type"] == "FileChange" and status == "completed":
        turn["edits"] = turn.get("edits", 0) + 1
    if item["type"] != "CommandExecution" or status not in ("completed", "failed"):
        return
    command = item.get("command") or ""
    if isinstance(command, list):
        command = " ".join(command)
    if not command:
        command = " ".join(cmd.get("cmd", "") for cmd in item.get("parsed_cmd", []))
    counts = summary(command, item.get("aggregated_output") or "")
    suite = key(str(item.get("cwd", "")) + "\0" + command)
    if counts is None:
        if suite in turn.get("runs", {}):
            turn["runs"][suite] = dict(counts=(0, 0, 0), edits=turn.get("edits", 0), failed=True)
        return
    runs = turn.setdefault("runs", {})
    previous = runs.get(suite)
    edits = turn.get("edits", 0)
    if previous and previous["failed"] and edits > previous["edits"]:
        turn["corrections"] = turn.get("corrections", 0) + 1
    runs[suite] = dict(counts=counts, edits=edits, failed=bool(counts[1] or status == "failed"))


def evaluate(turn, completed):
    runs = turn.get("runs", {}).values()
    if not runs:
        return
    passed, failed, skipped = map(sum, zip(*(run["counts"] for run in runs)))
    quality = dict(evaluator="test.runner-v1", rubric_version="tests-v1",
                   tests=dict(passed=passed, failed=failed, skipped=skipped),
                   outcome="inconclusive")
    if "corrections" in turn:
        quality["corrections"] = turn["corrections"]
    if completed and passed + failed:
        if failed or not any(r["failed"] for r in runs):
            quality.update(outcome="fail" if failed else "pass",
                           score=round(100 * passed / (passed + failed)),
                           criteria=["tests.failed" if failed else "tests.passed"])
    return quality
