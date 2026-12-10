#!/usr/bin/env python3
"""Tests of the LC-MS method-file schema and tools/validate_method.py. Standard library only.

    python3 tests/run_tests.py                      # everything that needs no MS-DIAL checkout
    python3 tests/run_tests.py --msdial-repo PATH   # also regenerate the schema and compare

Three kinds of check:

1. Against the real Console. tests/expected/<name>.console.json holds what MS-DIAL Console
   5.5.261105 itself wrote for tests/methods/<name>.txt (tools/record_console_truth.py): its key
   record and whether it refused the run; tests/expected/net48/ holds the same from the Windows
   build, checked with --runtime net48. The validator must reproduce the key record exactly
   (or report that the Console writes none), exit 2 exactly when the Console refused, and give,
   as its first refusal's console_message, exactly the line the Console printed.
2. Regression. tests/expected/<name>.expect.json lists the exit status and the warnings and
   refusals the validator reports (reviewed by hand; --write-expectations rewrites them).
3. The schema itself: structure, counts, aliases, the template validating against it, and,
   with --msdial-repo, that tools/generate_schema.py reproduces it byte for byte.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import validate_method as vm  # noqa: E402

SCHEMA_PATH = ROOT / "schema" / vm.SCHEMA_NAME
DUMP_PATH = ROOT / "schema" / "sources" / "release-dump-lcms-5.5.261105.json"
METHODS = ROOT / "tests" / "methods"
EXPECTED = ROOT / "tests" / "expected"
MSDIAL_REPO = None


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def findings_of(report):
    return [[f["level"], f["code"], f["line"]] for f in report.findings if f["level"] in ("refusal", "warning")]


class AgainstConsole(unittest.TestCase):
    """The validator against what the release Console recorded."""

    def test_every_method_file_has_console_truth(self):
        for method in sorted(METHODS.glob("*.txt")):
            self.assertTrue((EXPECTED / f"{method.stem}.console.json").exists(), method.name)
            self.assertTrue((EXPECTED / "net48" / f"{method.stem}.console.json").exists(), method.name)

    def test_key_record_and_refusal(self):
        schema = load_schema()
        runs = [(p, "net8") for p in sorted(EXPECTED.glob("*.console.json"))]
        runs += [(p, "net48") for p in sorted((EXPECTED / "net48").glob("*.console.json"))]
        self.assertGreater(len(runs), len(list(METHODS.glob("*.txt"))))
        for truth_path, runtime in runs:
            truth = json.loads(truth_path.read_text(encoding="utf-8"))
            method = METHODS / truth["method_file"]
            with self.subTest(method=method.name, runtime=runtime):
                report = vm.check(method, schema, runtime=runtime)
                if truth["keys"] is None:
                    self.assertFalse(report.record_written, "the Console wrote no key record")
                else:
                    self.assertTrue(report.record_written, "the Console wrote a key record")
                    self.assertEqual(truth["keys"], report.keys, "key record differs from the Console's")
                self.assertEqual(truth["refused"], report.exit_code == vm.EXIT_REFUSED, "refusal differs from the Console's")
                if truth["refused"]:
                    first = next(f for f in report.findings if f["level"] == "refusal")
                    # The Windows console writes a character outside ASCII as '?'.
                    shown = "".join(c if ord(c) < 128 else "?" for c in first["console_message"] or "")
                    self.assertEqual(truth["refusal"], shown,
                                     f"the Console refused with {truth['refusal']!r}; the validator's first refusal says it prints {first['console_message']!r}")


class Regression(unittest.TestCase):
    def test_findings(self):
        schema = load_schema()
        for method in sorted(METHODS.glob("*.txt")):
            expect_path = EXPECTED / f"{method.stem}.expect.json"
            with self.subTest(method=method.name):
                self.assertTrue(expect_path.exists(), f"missing {expect_path.name}")
                expect = json.loads(expect_path.read_text(encoding="utf-8"))
                report = vm.check(method, schema)
                self.assertEqual(expect["exit_code"], report.exit_code)
                self.assertEqual(expect["findings"], findings_of(report))

    def test_task_cases(self):
        """The four cases the validator exists for."""
        schema = load_schema()
        cases = {
            "template-lcms.txt": (vm.EXIT_OK, None),
            "unknown-key.txt": (vm.EXIT_WARNINGS, "unrecognised-key"),
            "bad-enum.txt": (vm.EXIT_WARNINGS, "ignored-value"),
            "refused-blank-filtering.txt": (vm.EXIT_REFUSED, "blank-filtering-conflict"),
            "refused-automatic-rt-correction.txt": (vm.EXIT_REFUSED, "automatic-rt-correction-needs-alignment"),
            "lipid-class-order.txt": (vm.EXIT_WARNINGS, "order-dependent"),
        }
        for name, (code, finding) in cases.items():
            with self.subTest(method=name):
                report = vm.check(METHODS / name, schema)
                self.assertEqual(code, report.exit_code)
                if finding:
                    self.assertIn(finding, [f["code"] for f in report.findings])

    def test_command_line_exit_status(self):
        script = ROOT / "tools" / "validate_method.py"
        for name, code in (("template-lcms.txt", 0), ("unknown-key.txt", 1), ("refused-blank-filtering.txt", 2)):
            with self.subTest(method=name):
                proc = subprocess.run([sys.executable, "-I", str(script), str(METHODS / name)], capture_output=True, text=True)
                self.assertEqual(code, proc.returncode, proc.stdout + proc.stderr)
        proc = subprocess.run([sys.executable, "-I", str(script), str(METHODS / "no-such-file.txt")], capture_output=True, text=True)
        self.assertEqual(2, proc.returncode)


class LineFormat(unittest.TestCase):
    def test_read_field_values(self):
        cases = {
            "Ion mode: Positive": ("Ion mode", "Positive"),
            "Ion mode = Negative": ("Ion mode", "Negative"),
            "MSP file path: C:\\lib\\a=b.msp": ("MSP file path", "C:\\lib\\a=b.msp"),
            "Key = a: b": ("Key", "a: b"),
            "  Key :  \"  quoted  \"  ": ("Key", "quoted"),
            "Key: 'single'": ("Key", "single"),
            "Key: \"unbalanced'": ("Key", "\"unbalanced'"),
            "Key: \"": ("Key", "\""),
            "Key:": ("Key", ""),
            ": value": ("", "value"),
            "# Ion mode: Positive": None,
            "   # indented comment": None,
            "x": None,
            "no separator": None,
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.assertEqual(expected, vm.read_field_values(line))

    def test_decode(self):
        self.assertEqual(("#\nIon mode: ??", "ASCII", [2]), vm.decode(b"#\nIon mode: \xc3\xa9"))
        self.assertEqual("Ion mode: \u00e9", vm.decode(b"\xef\xbb\xbfIon mode: \xc3\xa9")[0])
        self.assertEqual("Ion mode", vm.decode("\ufeffIon mode".encode("utf-16-le"))[0])

    def test_net48_paths(self):
        """Path.GetFullPath(Path.Combine(folder, path)) on .NET Framework 4.8, as observed."""
        illegal, unsupported = "Illegal characters in path.", "The given path's format is not supported."
        cases = {
            'a"b.msp': illegal, "a<b": illegal, "a>b": illegal, "a|b": illegal, "a?b": illegal, "a*b": illegal,
            "a\tb": illegal, "???\\x.msp": illegal, r"C:\x\a:b.msp": unsupported, "lib:x": unsupported,
            "x:b.msp": None, r"\\?\C:\x": None, r"C:\libs\x.msp": None, r"lib\x.msp": None, "lib/x.msp": None,
            # Environment.ExpandEnvironmentVariables ends the path at its first NUL.
            "lib\x00x.msp": None, "a\x00|b.lbm": None, "a|\x00b": illegal, "\x00x.msp": "The path is not of a legal form.",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(expected, vm.net48_path_error(path))

    def test_split_lines(self):
        self.assertEqual(["a", "b", "", "c"], vm.split_lines("a\r\nb\r\rc\n"))

    def test_numbers(self):
        for text, value in (("1e3", 1000.0), ("+.5", 0.5), ("5.", 5.0), ("00.5", 0.5)):
            self.assertEqual(value, vm.parse_double(text))
        for text in ("1,5", "0x10", "Inf", ".e1", "1_000", "1 000", "5-", ""):
            self.assertIsNone(vm.parse_double(text), text)
        self.assertEqual(float("inf"), vm.parse_double("1e400"))
        self.assertEqual(5, vm.parse_count("5.0"))
        self.assertIsNone(vm.parse_count("5.5"))
        self.assertIsNone(vm.parse_int32("2.0"))
        self.assertIsNone(vm.parse_int32("2147483648"))
        # .NET number parsing accepts NULs after the number and its trailing white space.
        self.assertEqual(0.2, vm.parse_double("0.2\x00"))
        self.assertEqual(500, vm.parse_int32("500 \x00\x00"))
        self.assertIsNone(vm.parse_double("0.2\x00 "))
        self.assertIsNone(vm.parse_double("nan\x00"))

    def test_key_case(self):
        """string.ToLower() of the culture for the readers, OrdinalIgnoreCase for repeats, as observed."""
        self.assertEqual("ion mode", vm.net_lower("İon MODE"))
        self.assertNotEqual(vm.ordinal_fold("Ion mode"), vm.ordinal_fold("İon mode"))
        self.assertEqual(vm.ordinal_fold("Ion mode"), vm.ordinal_fold("ion MODE"))

    def test_adduct_numbers(self):
        """Adducts that pass the format check but stop the reader, as observed."""
        vm.check_adduct_numbers("[M+H]2147483647+", "net8")
        for adduct in ("[M+H]2147483648+", "[99999999999M+H]+", "[M+H]٢+"):
            with self.subTest(adduct=adduct):
                with self.assertRaises(vm.ReaderException):
                    vm.check_adduct_numbers(adduct, "net8")
        huge = "[M+" + "9" * 400 + "H]+"
        vm.check_adduct_numbers(huge, "net8")
        with self.assertRaises(vm.ReaderException):
            vm.check_adduct_numbers(huge, "net48")


class Schema(unittest.TestCase):
    def setUp(self):
        self.schema = load_schema()
        self.props = self.schema["properties"]

    def test_header(self):
        s = self.schema
        self.assertEqual("https://json-schema.org/draft/2020-12/schema", s["$schema"])
        self.assertEqual("MSDIAL-v5.5.261105", s["x-msdial-release"]["tag"])
        self.assertEqual("b0305d327c9b77816496c8bcc2bfdb7f259f6b97", s["x-msdial-release"]["commit"])
        self.assertIs(False, s["additionalProperties"])
        self.assertIn("generate_schema.py", s["$comment"])
        self.assertIn(s["x-msdial-release"]["commit"], s["$comment"])

    def test_counts(self):
        canonical = [k for k, p in self.props.items() if "$ref" not in p]
        aliases = [k for k, p in self.props.items() if "$ref" in p]
        self.assertEqual(180, len(canonical))
        self.assertEqual(20, len(aliases))

    def test_keys_are_lower_case_and_aliases_resolve(self):
        import re
        pattern = self.schema["propertyNames"]["pattern"]
        for key, prop in self.props.items():
            self.assertTrue(re.search(pattern, key), key)
            self.assertEqual(key, key.lower())
            if "$ref" in prop:
                self.assertTrue(prop.get("deprecated"), key)
                target = vm.resolve_ref(self.schema, prop["$ref"])
                self.assertNotIn("$ref", target, key)
                self.assertEqual(prop["x-msdial-alias-of"], prop["$ref"].rsplit("/", 1)[1].replace("~1", "/").replace("~0", "~"))
            else:
                self.assertEqual(key, prop["title"].lower())
                self.assertIn("x-msdial-source", prop)

    def test_template_keys_and_instance(self):
        report = vm.check(METHODS / "template-lcms.txt", self.schema)
        self.assertEqual([], vm.schema_errors(self.schema, report.instance, self.schema))
        in_template = {k for k, p in self.props.items() if p.get("x-msdial-in-template")}
        self.assertEqual(in_template, {k.lower() for k in report.keys["applied"] + report.keys["blank"]})

    def test_schema_rejects_what_the_console_ignores(self):
        unknown = vm.check(METHODS / "unknown-key.txt", self.schema)
        self.assertTrue(any("is not allowed" in e for e in vm.schema_errors(self.schema, unknown.instance, self.schema)))
        bad = vm.check(METHODS / "bad-enum.txt", self.schema)
        errors = vm.schema_errors(self.schema, bad.instance, self.schema)
        for key in ("ion mode", "acquisition type", "smoothing method", "solvent type", "blank filtering", "lipid rt check", "lipid rt check operating point"):
            self.assertTrue(any(e.startswith(key + ":") for e in errors), key)

    def test_dump_matches_release(self):
        dump = json.loads(DUMP_PATH.read_text(encoding="utf-8"))
        self.assertEqual(self.schema["x-msdial-release"]["commit"], dump["build_commit"])

    def test_regenerates_identically(self):
        if MSDIAL_REPO is None:
            self.skipTest("pass --msdial-repo to regenerate the schema from the tag")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "schema.json"
            subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "generate_schema.py"), "--msdial-repo", str(MSDIAL_REPO),
                            "--template", str(METHODS / "template-lcms.txt"), "--dump", str(DUMP_PATH), "--out", str(out)],
                           check=True, capture_output=True, text=True)
            committed = SCHEMA_PATH.read_bytes().replace(b"\r\n", b"\n")  # a checkout may have CRLF line ends
            self.assertEqual(committed, out.read_bytes(), "the committed schema is not what the generator writes")


def write_expectations():
    schema = load_schema()
    for method in sorted(METHODS.glob("*.txt")):
        report = vm.check(method, schema)
        data = {"method_file": method.name, "exit_code": report.exit_code, "findings": findings_of(report)}
        text = json.dumps(data, indent=1)
        (EXPECTED / f"{method.stem}.expect.json").write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"{method.name}: exit {report.exit_code}, {len(data['findings'])} findings")


def main():
    global MSDIAL_REPO
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--msdial-repo", type=Path, help="MsdialWorkbench checkout holding the release tag (read with git show only)")
    ap.add_argument("--write-expectations", action="store_true", help="rewrite tests/expected/*.expect.json from the current validator")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.write_expectations:
        write_expectations()
        return 0
    MSDIAL_REPO = args.msdial_repo
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
