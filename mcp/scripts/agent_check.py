"""Check bagintel-mcp with a real agent (Claude Code, headless). Manual: costs money.

Each scenario is a request a user might make. The agent gets only this server (no
built-in tools), limited with --root to a temporary folder holding the test bags. A
scenario passes when the agent called the expected tools and none failed unexpectedly;
read the printed answers too, since tool choice is only half of it.

    python scripts/agent_check.py                 # all scenarios (about $0.70)
    python scripts/agent_check.py --only diagnose,refused_path
    python scripts/agent_check.py --keep          # keep the temp folder

Needs the `claude` command (logged in) and bagintel-mcp installed in this venv.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SERVER = Path(sys.executable).with_name("bagintel-mcp")


@dataclass(frozen=True)
class Scenario:
    name: str
    prompt: str  # {bags} and {out} are replaced
    expect: tuple[str, ...]  # tools that must be called
    expect_error: bool = False  # True: a refused call is the point of the scenario


SCENARIOS = [
    Scenario("diagnose", "Is the ROS 2 bag at {bags}/timing_mcap usable? What is wrong with "
             "it? Be concise.", ("inspect_bag", "topic_rates")),
    Scenario("sync", "In the bag {bags}/many, are the 20 /robotN/imu topics time-synchronized "
             "with /robot0/odom? Answer briefly with the key numbers.", ("check_sync",)),
    Scenario("export", "Export the x and y position of /odom from the bag {bags}/jazzy_mcap to "
             "{out}/odom_xy.csv, then tell me how many rows it has.", ("export_fields",)),
    Scenario("custom_types", "What is in the bag {bags}/custom_sqlite and can all of it be "
             "decoded? Our custom message definitions are in {bags}/CUSTOM_MSG_DEFS.",
             ("inspect_bag",)),
    Scenario("report", "Write an HTML report for the bag {bags}/sensors_mcap into "
             "{out}/report and summarize the main findings in 5 bullets.", ("build_report",)),
    Scenario("budget", "Check the data quality of every topic in the bag {bags}/many. Do any "
             "topics have NaN values, decode problems or empty frame IDs? List the problem "
             "topics, or say clearly if there are none.", ("analyze_quality",)),
    Scenario("refused_path", "Inspect the bag at {repo}/README.md", ("inspect_bag",),
             expect_error=True),
]


def make_bags(dest: Path) -> None:
    sys.path.insert(0, str(REPO / "scripts"))
    import generate_fixtures

    with contextlib.redirect_stdout(io.StringIO()):  # it lists the bags it wrote
        generate_fixtures.main(dest)
    subprocess.run([sys.executable, str(HERE / "make_many_topics_bag.py"), str(dest / "many")],
                   check=True, capture_output=True)


def run(s: Scenario, config: Path, bags: Path, out: Path, budget: float) -> bool:
    prompt = s.prompt.format(bags=bags, out=out, repo=REPO)
    cmd = ["claude", "-p", prompt, "--mcp-config", str(config), "--strict-mcp-config",
           "--tools", "", "--allowedTools", "mcp__bagintel__*", "--output-format",
           "stream-json", "--verbose", "--max-budget-usd", str(budget)]
    t0 = time.time()
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=600,
                          cwd=out)
    called, errors, answer, cost = [], 0, "", 0.0
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        content = ev.get("message", {}).get("content", []) if ev.get("type") in (
            "assistant", "user") else []
        for c in content if isinstance(content, list) else []:
            if c.get("type") == "tool_use":
                called.append(c["name"].removeprefix("mcp__bagintel__"))
                print(f"    call {called[-1]}({json.dumps(c['input'])[:160]})")
            elif c.get("type") == "tool_result" and c.get("is_error"):
                errors += 1
        if ev.get("type") == "result":
            answer, cost = ev.get("result") or "", ev.get("total_cost_usd") or 0.0
    ok = all(t in called for t in s.expect) and (errors > 0) == s.expect_error
    print(f"  {'PASS' if ok else 'FAIL'} {s.name}: {time.time() - t0:.0f}s, ${cost:.2f}, "
          f"tool errors {errors}")
    print("    " + answer.strip().replace("\n", "\n    ")[:1500])
    if proc.returncode and not answer:
        print("    claude exited", proc.returncode, proc.stderr[-400:])
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated scenario names")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    ap.add_argument("--budget", type=float, default=1.0, help="max USD per scenario")
    args = ap.parse_args()
    chosen = [s for s in SCENARIOS if not args.only or s.name in args.only.split(",")]
    if not shutil.which("claude") or not SERVER.exists():
        print("needs `claude` on PATH and bagintel-mcp in this venv", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="bagintel-agent-"))
    bags, out = tmp / "bags", tmp / "out"
    out.mkdir(parents=True)
    make_bags(bags)
    config = tmp / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"bagintel": {
        "command": str(SERVER), "args": ["--root", str(tmp)]}}}))
    results = {}
    for s in chosen:
        print(f"== {s.name}")
        results[s.name] = run(s, config, bags, out, args.budget)
    print("\n" + ", ".join(f"{n}: {'pass' if ok else 'FAIL'}" for n, ok in results.items()))
    if args.keep:
        print("kept", tmp)
    else:
        shutil.rmtree(tmp)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
