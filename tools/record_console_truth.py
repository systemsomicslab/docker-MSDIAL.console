#!/usr/bin/env python3
"""Record what the real MS-DIAL Console does with each test method file.

For every tests/methods/*.txt this copies the file into a fresh temporary folder, runs

    <console> lcms --input <empty folder> --output <folder> --method <copy>

and keeps what the Console decided from the method file alone: its key record
(<stem>.keys.json: applied, unrecognised, unusable, blank, repeated) and whether it refused the
run before loading any data. With an empty input folder the Console stops at "No input file
existed." once the method file has passed every start-up check, so a run that never prints
"Loading analysis files.." was refused by the method file.

The results go to tests/expected/<stem>.console.json; tests/run_tests.py compares
validate_method.py with them. Run this again for every new release, with that release's Console.

Examples:
    python3 tools/record_console_truth.py --console /opt/msdial/MSDIALCUI
    python3 tools/record_console_truth.py --console dotnet path/to/MSDIALCUI.dll
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_LISTS = ("applied", "unrecognised", "unusable", "blank", "repeated")


def run(console: list, args: list, cwd: Path) -> tuple:
    proc = subprocess.run(console + args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, proc.stderr


def refusal_message(stdout: str, stderr: str):
    """The Console's own words for a refusal, without stack traces or local paths."""
    for line in stderr.splitlines():
        if line.strip():
            return line.strip()
    for line in stdout.splitlines():
        # MainProcess prints "{InnerException} -- {Message} -- {StackTrace}" for an exception.
        if " -- " in line:
            parts = line.split(" -- ")
            if len(parts) >= 2:
                return parts[1].strip()
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--console", nargs="+", required=True, help="the command that starts MSDIALCUI")
    ap.add_argument("--label", required=True, help="which build ran, recorded in the output (e.g. the release asset name)")
    ap.add_argument("--methods", type=Path, default=ROOT / "tests" / "methods")
    ap.add_argument("--out", type=Path, default=ROOT / "tests" / "expected")
    args = ap.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        _, version, _ = run(args.console, ["--version"], Path(tmp))
    version_lines = [l.strip() for l in version.splitlines() if l.strip()]
    args.out.mkdir(parents=True, exist_ok=True)
    for method in sorted(args.methods.glob("*.txt")):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "input").mkdir()
            (work / "output").mkdir()
            copy = work / method.name
            shutil.copyfile(method, copy)
            code, stdout, stderr = run(args.console, ["lcms", "--input", "input", "--output", "output", "--method", method.name], work)
            record_path = work / (method.stem + ".keys.json")
            record = json.loads(record_path.read_text(encoding="utf-8-sig")) if record_path.exists() else None
        refused = "Loading analysis files.." not in stdout
        result = {
            "console": {"label": args.label, "version": version_lines},
            "method_file": method.name,
            "refused": refused,
            "refusal": refusal_message(stdout, stderr) if refused else None,
            "keys": {k: record[k] for k in KEY_LISTS} if record else None,
        }
        target = args.out / (method.stem + ".console.json")
        target.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"{method.name}: {'REFUSED' if refused else 'accepted'}" + (f" ({result['refusal']})" if refused else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
