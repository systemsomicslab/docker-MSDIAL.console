#!/usr/bin/env python3
"""Check an LC-MS method file for MS-DIAL Console 5.5.261105 before a run.

Reads the method file exactly as that release's Console does (ConfigParser.ReadForLcmsParameter
at tag MSDIAL-v5.5.261105), validates every value against
schema/msdial-console-method-lcms-5.5.261105.schema.json, and applies the start-up refusals the
release decides from the method file alone. It reports:

* what the Console's key record (<stem>.keys.json) will list: applied, unrecognised, unusable,
  blank and repeated keys;
* values the Console records as applied but does not use (the older enum keys keep their
  default without a word), adduct and lipid-class entries it drops, order-dependent lines,
  and different spellings of one setting where the last line wins;
* the refusals the run would stop on.

Exit status: 0 the file is fine, 1 warnings (the Console would run, but not necessarily with
what the file says), 2 the Console would refuse the file (or it cannot be read).

Standard library only (Python 3.8 or later). By default the check emulates the net8 build that
the Docker image and Galaxy run; --runtime net48 emulates the Windows build. The two differ only
in non-finite numbers (NaN, Infinity, 1e400): net8 stores them, net48 records them as unusable.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

SCHEMA_NAME = "msdial-console-method-lcms-5.5.261105.schema.json"
DEFAULT_SCHEMA = Path(__file__).resolve().parent.parent / "schema" / SCHEMA_NAME

EXIT_OK, EXIT_WARNINGS, EXIT_REFUSED = 0, 1, 2

# char.IsWhiteSpace in .NET, which string.Trim() removes.
NET_WHITESPACE = set(
    "\x09\x0a\x0b\x0c\x0d\x20\x85\xa0\u1680\u2000\u2001\u2002\u2003"
    "\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)

FLOAT_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
NONFINITE_RE = re.compile(r"[+-]?(?:nan|infinity)", re.IGNORECASE)
INT_RE = re.compile(r"[+-]?[0-9]+")
INT32_MIN, INT32_MAX = -2147483648, 2147483647

# AdductIonParser.IonTypeFormatChecker and GetChargeNumber (Common/CommonStandard/Parser/AdductIonParser.cs).
ADDUCT_FORMAT_RE = re.compile(r"^\[\d*M\s?[ A-Za-z0-9+-]*\]\.?\d*[+-]\.?$")
ADDUCT_CHARGE_RE = re.compile(r"](?P<charge>\d+)?[+-]")

# Storage names the release-specific rules below read. They are checked against the schema so
# that this script stops on a schema of another release instead of applying the wrong rules.
S = {
    "ion_mode": "IonMode",
    "is_private": "IsLabPrivate",
    "solvent": "LipidQueryContainer.SolventType",
    "lipid_class": "LipidQueryContainer",
    "machine": "ProjectParam.MachineCategory",
    "together": "TogetherWithAlignment",
    "rtc_execute": "RetentionTimeCorrectionCommon.RetentionTimeCorrectionParam.ExcuteRtCorrection",
    "rtc_library": "CompoundListForRtCorrectionPath",
    "auto_execute": "AlignmentBaseParam.AutomaticRtCorrection.Execute",
    "auto_anchor_mode": "AlignmentBaseParam.AutomaticRtCorrection.AnchorMode",
    "auto_anchor_library": "AlignmentBaseParam.AutomaticRtCorrection.AnchorLibraryFilePath",
    "preview_only": "Console.AutomaticRtCorrectionPreviewOnly",
    "ms1_alignment_tolerance": "Ms1AlignmentTolerance",
    "auto_rt_bin": "AlignmentBaseParam.AutomaticRtCorrection.RtBinWidth",
    "auto_match_rt": "AlignmentBaseParam.AutomaticRtCorrection.MatchRtTolerance",
    "auto_min_anchors": "AlignmentBaseParam.AutomaticRtCorrection.MinimumAnchorCount",
    "auto_max_anchors": "AlignmentBaseParam.AutomaticRtCorrection.MaximumAnchorCount",
    "auto_intensity_q": "AlignmentBaseParam.AutomaticRtCorrection.IntensityQuantile",
    "auto_width_q": "AlignmentBaseParam.AutomaticRtCorrection.MaximumPeakWidthQuantile",
    "auto_coverage": "AlignmentBaseParam.AutomaticRtCorrection.MinimumSampleCoverage",
    "auto_centrality": "AlignmentBaseParam.AutomaticRtCorrection.ReferenceCentralityWeight",
    "auto_local_window": "AlignmentBaseParam.AutomaticRtCorrection.LocalSupportRtWindow",
    "auto_anchor_rt_weight": "AlignmentBaseParam.AutomaticRtCorrection.AnchorPeakSelectionRtWeight",
    "blank_filtering": "BlankFiltering",
    "fold_change": "FoldChangeForBlankFiltering",
}
# The four spellings BlankFilteringConflict reads (ConfigParser.cs, release 5.5.261105).
BLANK_FILTERING_KEY = "blank filtering"
FOLD_CHANGE_KEY = "fold change for blank filtering"
SAMPLE_MAX_KEY = "sample max / blank average"
SAMPLE_AVERAGE_KEY = "sample average / blank average"
BLANK_FILTERING_GROUP = {BLANK_FILTERING_KEY, FOLD_CHANGE_KEY, SAMPLE_MAX_KEY, SAMPLE_AVERAGE_KEY}
PATH_TARGET_RE = re.compile(r"(FilePath|Path)$")
# ConfigParser.ResolveFilePaths at the end of ReadForLcmsParameter (release 5.5.261105).
RESOLVED_PATH_STORAGES = (
    "MspFilePath", "LbmFilePath", "TextDBFilePath", "IsotopeTextDBFilePath", "CompoundListInTargetModePath",
    "CompoundListForRtCorrectionPath", "ReferenceFileParam.RtCorrectionPeakSelectionFilePath",
    "AlignmentBaseParam.AutomaticRtCorrection.AnchorLibraryFilePath",
)
# Characters .NET Framework 4.8 refuses in Path.GetFullPath (checked with the net48 asset).
NET48_ILLEGAL_PATH_CHARS = set('"<>|*?') | {chr(c) for c in range(32)}


def float32(x: float) -> float:
    if math.isnan(x) or math.isinf(x):
        return x
    try:
        return struct.unpack("f", struct.pack("f", x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def net_trim(s: str) -> str:
    start, end = 0, len(s)
    while start < end and s[start] in NET_WHITESPACE:
        start += 1
    while end > start and s[end - 1] in NET_WHITESPACE:
        end -= 1
    return s[start:end]


def net_trim_start(s: str) -> str:
    start = 0
    while start < len(s) and s[start] in NET_WHITESPACE:
        start += 1
    return s[start:]


# ---------------------------------------------------------------------------------------------
# Reading the file as the Console does
# ---------------------------------------------------------------------------------------------

def decode(data: bytes):
    """StreamReader(path, Encoding.ASCII) with byte-order-mark detection."""
    if data.startswith(b"\x00\x00\xfe\xff"):
        return data[4:].decode("utf-32-be", errors="replace"), "UTF-32 BE (BOM)", []
    if data.startswith(b"\xff\xfe\x00\x00"):
        return data[4:].decode("utf-32-le", errors="replace"), "UTF-32 LE (BOM)", []
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace"), "UTF-16 BE (BOM)", []
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", errors="replace"), "UTF-16 LE (BOM)", []
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace"), "UTF-8 (BOM)", []
    non_ascii_lines = sorted({data.count(b"\n", 0, i) + 1 for i, b in enumerate(data) if b >= 0x80})
    return "".join(chr(b) if b < 0x80 else "?" for b in data), "ASCII", non_ascii_lines


def split_lines(text: str):
    """TextReader.ReadLine: CR, LF or CRLF; a final line terminator does not start a line."""
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def read_field_values(line: str):
    """ConfigParser.readFieldValues: (key, value) or None when the line is skipped."""
    if len(line) < 2:
        return None
    if net_trim_start(line).startswith("#"):
        return None
    indexes = [i for i in (line.find(":"), line.find("=")) if i >= 0]
    if not indexes:
        return None
    sep = min(indexes)
    key = net_trim(line[:sep])
    value = net_trim(line[sep + 1:])
    if len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
        value = net_trim(value[1:-1])
    return key, value


# ---------------------------------------------------------------------------------------------
# Value parsers, one per x-msdial-parser kind (the arms of ConfigParser.ReadCommonParameter etc.)
# ---------------------------------------------------------------------------------------------

class Parsed:
    """outcome: 'applied' (value used), 'ignored' (recorded applied, default kept),
    'unusable' (recorded unusable, default kept)."""

    def __init__(self, outcome, value=None, note=None, dropped=None, storage_value=None):
        self.outcome = outcome
        self.value = value
        self.note = note
        self.dropped = dropped or []
        self.storage_value = value if storage_value is None else storage_value


def parse_double(text: str, runtime: str = "net8"):
    """double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture).

    The LC-MS number arms pass the lower-cased value. .NET 8 reads 'nan' and 'infinity' in any
    case and reads an overflow (1e400) as Infinity; .NET Framework 4.8 accepts only the exact
    symbols 'NaN' and 'Infinity', which lower-casing has already destroyed, and fails on
    overflow. So on net48 no non-finite value ever reaches a parameter."""
    t = net_trim(text)
    if FLOAT_RE.fullmatch(t):
        v = float(t)
        if runtime == "net48" and math.isinf(v):
            return None
        return v
    if runtime == "net48":
        return None
    if NONFINITE_RE.fullmatch(t):
        body = t.lstrip("+-").lower()
        if body == "nan":
            return math.nan
        return -math.inf if t.startswith("-") else math.inf
    return None


def parse_int32(text: str):
    t = net_trim(text)
    if INT_RE.fullmatch(t):
        v = int(t)
        if INT32_MIN <= v <= INT32_MAX:
            return v
    return None


def parse_count(text: str):
    """ConfigParser.Count: an int, or a real number naming a whole number."""
    v = parse_int32(text)
    if v is not None:
        return v
    d = parse_double(text)
    if d is None or not math.isfinite(d):
        return None
    if abs(d - round(d)) < 1e-9 and INT32_MIN <= d <= INT32_MAX:
        return int(round(d))
    return None


def enum_try_parse(text: str, names, values):
    """Enum.TryParse(text, ignoreCase: true) for an int-based enum: an integer, or a comma list of
    member names OR-ed together. Returns the integer value or None."""
    t = net_trim(text)
    if t and (t[0].isdigit() or t[0] in "+-"):
        v = parse_int32(t)
        if v is not None:
            return v
    result = 0
    for part in t.split(","):
        p = net_trim(part)
        match = [v for n, v in zip(names, values) if n.lower() == p.lower()]
        if not p or not match:
            return None
        result |= match[0]
    return result


def adduct_format_ok(adduct: str) -> bool:
    return bool(ADDUCT_FORMAT_RE.match(adduct)) and bool(ADDUCT_CHARGE_RE.search(adduct))


def adduct_polarity(adduct: str):
    tail = adduct.split("]", 1)[1] if "]" in adduct else ""
    return "Positive" if "+" in tail else "Negative"


def parse_value(prop: dict, text: str, runtime: str = "net8") -> Parsed:
    kind = prop["x-msdial-parser"]
    if kind == "number":
        v = parse_double(text, runtime)
        if v is None:
            return Parsed("unusable")
        lo, hi = prop.get("minimum"), prop.get("maximum")
        # The arms throw on v < min || v > max; NaN passes, as in C#.
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            return Parsed("unusable", note="out of range")
        return Parsed("applied", v)
    if kind == "count":
        v = parse_count(text)
        if v is None:
            return Parsed("unusable")
        if prop.get("minimum") is not None and v < prop["minimum"]:
            return Parsed("unusable", note="out of range")
        return Parsed("applied", v)
    if kind == "int":
        v = parse_int32(text)
        return Parsed("unusable") if v is None else Parsed("applied", v)
    if kind == "boolean":
        low = text.lower()
        if low in ("true", "false"):
            return Parsed("applied", low == "true")
        return Parsed("unusable")
    if kind == "auto-or-boolean":
        low = text.lower()
        if low == "auto":
            return Parsed("applied", "Auto")
        if low in ("true", "false"):
            return Parsed("applied", low == "true")
        return Parsed("unusable")
    if kind in ("named-enum", "anchor-mode"):
        t = text.replace("_", "").replace(" ", "") if kind == "anchor-mode" else text
        t = net_trim(t)
        for name in prop["enum"]:
            if name.lower() == t.lower():
                return Parsed("applied", name)
        return Parsed("unusable")
    if kind == "legacy-enum":
        spellings = prop["x-msdial-accepted-spellings"]
        probe = text if prop["x-msdial-case-sensitive-values"] else text.lower()
        if probe in spellings:
            return Parsed("applied", prop["enum"][spellings.index(probe)])
        return Parsed("ignored", text)
    if kind in ("enum-tryparse-ignored", "enum-tryparse-defined"):
        codes = prop["x-msdial-integer-codes"]
        names = list(codes.values())
        values = [int(k) for k in codes]
        v = enum_try_parse(text, names, values)
        defined = v is not None and str(v) in codes
        form = "integer code" if INT_RE.fullmatch(net_trim(text)) else ("combined names" if "," in text else None)
        if kind == "enum-tryparse-defined":
            if not defined:
                return Parsed("unusable")
            return Parsed("applied", codes[str(v)], note=form)
        if v is None:
            return Parsed("ignored", text)
        if not defined:
            return Parsed("applied", str(v), note="undefined code")
        return Parsed("applied", codes[str(v)], note=form)
    if kind == "adduct-list":
        kept, dropped = [], []
        for entry in text.split(","):
            e = net_trim(entry)
            (kept if adduct_format_ok(e) else dropped).append(e)
        if not kept:
            return Parsed("unusable", dropped=dropped)
        return Parsed("applied", ",".join(kept), dropped=dropped)
    if kind == "excluded-mass-list":
        pairs = []
        for entry in text.split(";"):
            e = net_trim(entry)
            if not e:
                continue
            parts = [p for p in re.split(r"[: \t]", e) if p]
            if len(parts) != 2:
                return Parsed("unusable", note=f"entry '{e}' is not an m/z and a tolerance")
            mass, tol = parse_double(parts[0]), parse_double(parts[1])
            if mass is None or tol is None or not (mass >= 0) or math.isinf(mass) or not (tol >= 0.0001) or math.isinf(tol):
                return Parsed("unusable", note=f"entry '{e}' needs m/z >= 0 and tolerance >= 0.0001")
            pairs.append((mass, tol))
        if not pairs:
            return Parsed("unusable")
        return Parsed("applied", text)
    if kind == "lipid-class-list":
        return Parsed("applied", text)
    if kind == "text":
        return Parsed("applied", text)
    raise ValueError(f"unknown parser kind {kind}")


# ---------------------------------------------------------------------------------------------
# The small part of JSON Schema the schema uses
# ---------------------------------------------------------------------------------------------

def resolve_ref(root: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"only local $ref is supported: {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def schema_errors(node: dict, value, root: dict) -> list:
    errors = []
    if "$ref" in node:
        errors += schema_errors(resolve_ref(root, node["$ref"]), value, root)
    if "anyOf" in node and not any(not schema_errors(sub, value, root) for sub in node["anyOf"]):
        errors.append("matches none of the allowed forms")
    if "const" in node and value != node["const"]:
        errors.append(f"is not {node['const']!r}")
    if "enum" in node and value not in node["enum"]:
        errors.append("is not one of " + ", ".join(map(str, node["enum"])))
    t = node.get("type")
    if t is not None:
        ok = {
            "string": isinstance(value, str),
            "boolean": isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "object": isinstance(value, dict),
        }[t]
        if ok and t == "number" and isinstance(value, float) and not math.isfinite(value):
            ok = False
        if not ok:
            errors.append(f"is not of type {t}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in node and not (value >= node["minimum"]):
            errors.append(f"is below {node['minimum']}")
        if "maximum" in node and not (value <= node["maximum"]):
            errors.append(f"is above {node['maximum']}")
    if isinstance(value, dict):
        props = node.get("properties", {})
        pattern = node.get("propertyNames", {}).get("pattern")
        for k, v in value.items():
            if pattern and not re.search(pattern, k):
                errors.append(f"key {k!r} does not match {pattern}")
            if k in props:
                errors += [f"{k}: {e}" for e in schema_errors(props[k], v, root)]
            elif node.get("additionalProperties") is False:
                errors.append(f"key {k!r} is not allowed")
    return errors


# ---------------------------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------------------------

class Report:
    def __init__(self, path: Path, schema: dict):
        self.path = path
        self.schema = schema
        self.findings = []
        self.keys = {"applied": [], "unrecognised": [], "unusable": [], "blank": [], "repeated": []}
        self.instance = {}
        self.effective = {}
        self.encoding = None
        self.runtime = "net8"

    def add(self, level, code, message, line=None, key=None, source=None):
        self.findings.append({"level": level, "code": code, "line": line, "key": key, "message": message, "source": source})

    @property
    def exit_code(self):
        if any(f["level"] == "refusal" for f in self.findings):
            return EXIT_REFUSED
        if any(f["level"] == "warning" for f in self.findings):
            return EXIT_WARNINGS
        return EXIT_OK


def canonical_prop(schema, key_lower):
    props = schema["properties"]
    prop = props.get(key_lower)
    if prop is None:
        return None, None
    if "$ref" in prop:
        canonical = prop["x-msdial-alias-of"]
        return canonical, resolve_ref(schema, prop["$ref"])
    return key_lower, prop


def storage_value_for(prop, value):
    """Value in the units of the storage (the cosine-scale keys store their square)."""
    if prop.get("x-msdial-scale", "").startswith("cosine") and isinstance(value, (int, float)):
        return float32(float32(value) * float32(value))
    if isinstance(value, float):
        return float32(value)
    return value


def check(path: Path, schema: dict, check_paths: bool = False, runtime: str = "net8") -> Report:
    """runtime: net8 (Linux build, the Docker image and Galaxy; the default) or net48 (the
    Windows build). They differ in reading non-finite numbers and in the path characters
    .NET Framework refuses."""
    report = Report(path, schema)
    report.runtime = runtime
    props = schema["properties"]
    storages = {t for p in props.values() for t in p.get("x-msdial-target", [])}
    missing = [s for s in list(S.values()) + list(RESOLVED_PATH_STORAGES) if s not in storages]
    if missing:
        raise SystemExit(f"validate_method: the schema lacks {missing}; it is not the 5.5.261105 LC-MS schema this script's rules are written for")

    try:
        data = path.read_bytes()
    except OSError as error:
        report.add("refusal", "unreadable", f"the method file cannot be read: {error}")
        return report
    text, encoding, non_ascii = decode(data)
    report.encoding = encoding
    if non_ascii:
        report.add("warning", "non-ascii", "non-ASCII bytes without a byte-order mark are read as '?' (the LC-MS reader decodes ASCII): lines " + ", ".join(map(str, non_ascii[:20])))

    defaults = {}
    for key, p in props.items():
        if "$ref" in p:
            continue
        for t in p.get("x-msdial-target", []):
            if "default" in p and t not in defaults:
                defaults[t] = storage_value_for(p, p["default"])
    effective = dict(defaults)
    effective.setdefault(S["is_private"], False)

    occurrences = {}   # spelling (lower) -> {"key": first spelling, "lines": n, "used": value}
    order = []
    applied_lines = {}  # storage -> list of (line, spelling, value, storage_value)
    lipid_lines = []
    preview_unusable = None
    ion_mode_changes, private_changes, solvent_lines = [], [], []

    for number, line in enumerate(split_lines(text), start=1):
        field = read_field_values(line)
        if field is None:
            stripped = net_trim(line)
            if stripped and not stripped.startswith("#"):
                if len(line) < 2:
                    report.add("warning", "line-skipped", f"the line '{line}' is shorter than 2 characters; the Console skips it", number)
                else:
                    report.add("warning", "no-separator", f"the line '{stripped}' has neither ':' nor '='; the Console skips it without a word", number)
            continue
        key, value = field
        low = key.lower()
        occ = occurrences.get(low)
        if occ is None:
            occ = occurrences[low] = {"key": key, "lines": 0, "used": None, "line_numbers": []}
            order.append(low)
        occ["lines"] += 1
        occ["line_numbers"].append(number)
        if value == "":
            report.keys["blank"].append(key)
            continue
        canonical, prop = canonical_prop(schema, low)
        if prop is None:
            report.keys["unrecognised"].append(key)
            hint = difflib.get_close_matches(low, [k for k, p in props.items() if "$ref" not in p], n=1, cutoff=0.75)
            if key == "":
                message = f"the line '{net_trim(line)}' has no key before its separator; the Console records an empty key as unrecognised (NO EFFECT)"
            else:
                message = (f"'{key}' is not a key of the 5.5.261105 LC-MS reader (it may belong to another mode or a later release); the Console ignores it (NO EFFECT)"
                           + (f". Did you mean '{props[hint[0]]['title']}'?" if hint else "."))
            report.add("warning", "unrecognised-key", message, number, key)
            report.instance.setdefault(low, value)
            continue
        if low != canonical:
            report.add("info", "alias", f"'{key}' is an older spelling of '{prop['title']}'; it works, but the template writes '{prop['title']}'", number, key)
        parsed = parse_value(prop, value, runtime)
        src = prop.get("x-msdial-source")
        hint = " (text after a value is part of the value: comments go on their own line)" if re.search(r"\s#", value) else ""
        if parsed.outcome == "unusable":
            report.keys["unusable"].append(f"{key}: {value}")
            if parsed.note == "out of range":
                reason = "is out of the range this key accepts"
            elif parsed.note:
                reason = f"cannot be read ({parsed.note})"
            else:
                reason = "cannot be read"
            report.add("warning", "unusable-value", f"the value '{value}' of '{key}' {reason}; the Console records it as unusable and keeps the earlier value (default {json.dumps(prop.get('default'))}){hint}", number, key, src)
            if prop.get("x-msdial-target") == [S["preview_only"]]:
                preview_unusable = (number, value)
            report.instance.setdefault(low, value)
            continue
        # applied in the key record, whether or not the value takes effect
        report.keys["applied"].append(key)
        occ["used"] = value
        report.instance[low] = parsed.value
        errors = schema_errors(prop, parsed.value, schema)
        if parsed.outcome == "ignored":
            accepted = ", ".join(prop.get("enum", []))
            report.add("warning", "ignored-value",
                       f"'{key}: {value}' is recorded as APPLIED but changes nothing; the setting keeps its earlier value (default {prop.get('default')}). This key takes only {accepted}"
                       + (" (case-sensitive)" if prop.get("x-msdial-case-sensitive-values") else "") + hint, number, key, src)
            continue
        if parsed.note == "undefined code":
            report.add("warning", "undefined-enum-code", f"'{key}: {value}' is stored as the integer {parsed.value}, which names no member of the enum; the Console accepts it without a word", number, key, src)
        elif parsed.note == "combined names":
            report.add("warning", "enum-names-combined", f"'{key}: {value}' names several members; Enum.TryParse combines them bit by bit into {parsed.value}, which the Console uses without a word", number, key, src)
        elif parsed.note == "integer code":
            report.add("info", "enum-integer-code", f"'{key}: {value}' is read as the integer code of {parsed.value}; write the name", number, key)
        elif isinstance(parsed.value, float) and not math.isfinite(parsed.value):
            report.add("warning", "non-finite-number", f"'{key}: {value}' is not a finite number; the net8 build (Docker, Galaxy) stores it as it is, while the Windows net48 build records it as unusable", number, key, src)
        elif errors:
            report.add("warning", "outside-schema", f"'{key}: {value}' {'; '.join(errors)}", number, key, src)
        if parsed.dropped:
            report.add("warning", "entries-dropped", f"'{key}': the entries {', '.join(repr(d) for d in parsed.dropped)} fail the adduct format check and are dropped without a word", number, key, src)
        if prop.get("x-msdial-effect", {}).get("read_but_unused") and parsed.value != prop.get("default"):
            report.add("warning", "no-effect-in-release", f"'{key}: {value}': {prop['x-msdial-effect']['statement']}", number, key, prop["x-msdial-effect"]["source"])
        if runtime == "net8" and prop.get("x-msdial-parser") == "text" and PATH_TARGET_RE.search(prop["x-msdial-target"][0]) and re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", parsed.value):
            report.add("warning", "windows-path", f"'{key}: {value}' is a Windows path; on the Linux image (Docker, Galaxy) it is not rooted and is resolved against the method file's folder, so the file will not be found", number, key)
        # effective values and order-dependent keys
        targets = prop["x-msdial-target"]
        if targets == [S["lipid_class"]]:
            lipid_lines.append((number, key, value, effective[S["ion_mode"]], effective[S["is_private"]]))
            effective[S["solvent"]] = "CH3COONH4"
            continue
        if canonical in (SAMPLE_MAX_KEY, SAMPLE_AVERAGE_KEY):
            effective[S["blank_filtering"]] = "SampleMaxOverBlankAve" if canonical == SAMPLE_MAX_KEY else "SampleAveOverBlankAve"
            effective[S["fold_change"]] = float32(parsed.value)
            continue
        storage = targets[0]
        sv = storage_value_for(prop, parsed.value)
        if storage == S["ion_mode"] and sv != effective[storage]:
            ion_mode_changes.append((number, sv))
        if storage == S["is_private"] and sv != effective.get(storage):
            private_changes.append((number, sv))
        if storage == S["solvent"]:
            solvent_lines.append((number, sv))
        if storage == S["machine"] and sv != "LCMS":
            report.add("warning", "machine-category", f"'{key}: {value}' sets the project's machine category of an lcms run to {sv}; the Console stores it without checking it against the command", number, key, src)
        effective[storage] = sv
        if canonical not in BLANK_FILTERING_GROUP:
            applied_lines.setdefault(storage, []).append((number, key, value, sv))

    # repeated, as the key record lists them
    for low in order:
        occ = occurrences[low]
        if occ["lines"] > 1:
            report.keys["repeated"].append({"key": occ["key"], "lines": occ["lines"], "used": occ["used"]})
            used = "no line was applied" if occ["used"] is None else f"the last applied line is used: '{occ['used']}'"
            report.add("warning", "repeated-key", f"'{occ['key']}' is written on {occ['lines']} lines ({', '.join(map(str, occ['line_numbers']))}); {used}", occ["line_numbers"][-1], occ["key"])

    # different spellings of one setting
    for storage, entries in applied_lines.items():
        spellings = {e[1].lower() for e in entries}
        if len(spellings) > 1:
            values = {json.dumps(e[3]) for e in entries}
            last = entries[-1]
            level = "warning" if len(values) > 1 else "info"
            report.add(level, "same-setting", "one setting written with different keys: " + "; ".join(f"line {e[0]} '{e[1]}: {e[2]}'" for e in entries)
                       + f". The Console does not report this as repeated; the last line, {last[0]}, wins", last[0], last[1])

    # Searched lipid class
    lipid_prop = canonical_prop(schema, "searched lipid class")[1]
    queries = lipid_prop.get("x-msdial-lbm-queries", {})
    class_names = set(lipid_prop.get("x-msdial-lbm-class-names", []))
    for number, key, value, ion_mode, is_private in lipid_lines:
        skipped, selected = [], 0
        for entry in value.split(";"):
            parts = entry.split(" ")
            if len(parts) < 2:
                skipped.append((entry, "is not '<class> <adduct>'"))
                continue
            cls, adduct = parts[0], parts[1]
            if cls not in class_names:
                reason = "starts with a space, so its class name is empty" if cls == "" else f"'{cls}' is not an LbmClass name (case-sensitive)"
                skipped.append((entry, reason))
                continue
            if not adduct_format_ok(adduct):
                skipped.append((entry, f"'{adduct}' fails the adduct format check"))
                continue
            if f"{cls} {adduct}" in queries.get(ion_mode, []):
                selected += 1
            elif is_private:
                report.add("info", "lipid-class-unverified", f"'{entry}' is not a public {ion_mode} LBM query; with 'Is private version: True' it may be a laboratory-only query, which this check cannot see", number, key)
                selected += 1
            else:
                skipped.append((entry, f"the release has no {ion_mode} LBM query '{cls} {adduct}'"))
        for entry, reason in skipped:
            report.add("warning", "lipid-class-skipped", f"'Searched lipid class' entry '{entry}' is skipped without a word: {reason}", number, key, lipid_prop.get("x-msdial-source"))
        if selected == 0:
            report.add("warning", "lipid-class-none", "'Searched lipid class' selects no LBM query at all", number, key, lipid_prop.get("x-msdial-source"))
        later_ion = [c for c in ion_mode_changes if c[0] > number]
        if later_ion:
            report.add("warning", "order-dependent", f"'Searched lipid class' (line {number}) was read with Ion mode {ion_mode}; line {later_ion[0][0]} changes Ion mode to {later_ion[0][1]} afterwards, but the lipid queries stay those of {ion_mode}. Write Ion mode before Searched lipid class", number, key, lipid_prop.get("x-msdial-source"))
        later_private = [c for c in private_changes if c[0] > number]
        if later_private:
            report.add("warning", "order-dependent", f"'Searched lipid class' (line {number}) was read with 'Is private version: {is_private}'; line {later_private[0][0]} changes it afterwards, which does not change the queries already built", number, key, lipid_prop.get("x-msdial-source"))
        earlier_solvent = [s for s in solvent_lines if s[0] < number and s[1] != "CH3COONH4"]
        later_solvent = [s for s in solvent_lines if s[0] > number]
        if earlier_solvent and not later_solvent:
            report.add("warning", "order-dependent", f"'Solvent type: {earlier_solvent[-1][1]}' (line {earlier_solvent[-1][0]}) is reset to CH3COONH4 by 'Searched lipid class' on line {number}. Write Solvent type after Searched lipid class", earlier_solvent[-1][0], "Solvent type", lipid_prop.get("x-msdial-source"))
    if lipid_lines:
        report.add("info", "order-dependent-key", "'Searched lipid class' reads Ion mode, Is private version and Solvent type at its own line; keep Ion mode and Is private version before it and Solvent type after it", lipid_lines[-1][0], lipid_lines[-1][1])

    # adduct polarity (not checked by the Console)
    adduct_lines = applied_lines.get("SearchedAdductIons", [])
    if adduct_lines:
        number, key, value, sv = adduct_lines[-1]
        other = [a for a in str(sv).split(",") if adduct_polarity(a) != effective[S["ion_mode"]]]
        if other:
            report.add("warning", "adduct-polarity", f"'Searched adduct ions' lists {', '.join(other)}, which are not {effective[S['ion_mode']]} adducts; the Console does not check adduct polarity against Ion mode", number, key)

    report.effective = effective
    apply_refusals(report, schema, occurrences, effective, preview_unusable, runtime)
    if check_paths:
        check_library_paths(report, schema, effective)
    return report


def net48_path_error(value: str):
    """The exception .NET Framework's ResolvePathFromMethodFile raises for this path, or None."""
    expanded = re.sub(r"%([^%]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), net_trim(value))
    if expanded.startswith("\\\\?\\"):
        return None  # an extended-length path is passed through
    if any(c in NET48_ILLEGAL_PATH_CHARS for c in expanded):
        return "Illegal characters in path."
    after_drive = expanded[2:] if re.match(r"^[A-Za-z]:", expanded) else expanded
    if ":" in after_drive:
        return "The given path's format is not supported."
    return None


def apply_refusals(report, schema, occurrences, eff, preview_unusable, runtime):
    refusals = {r["id"]: r for r in schema.get("x-msdial-refusals", [])}

    def used(key):
        occ = occurrences.get(key)
        return occ["used"] if occ else None

    def refuse(rid, message, line=None):
        report.add("refusal", rid, message, line, None, refusals.get(rid, {}).get("source"))

    # 1. BlankFilteringConflict, raised when the key record is written
    mode, fold = used(BLANK_FILTERING_KEY), used(FOLD_CHANGE_KEY)
    smax, savg = used(SAMPLE_MAX_KEY), used(SAMPLE_AVERAGE_KEY)
    if smax is not None and savg is not None:
        refuse("blank-filtering-conflict", f"'Sample max / blank average: {smax}' and 'Sample average / blank average: {savg}' choose different blank filtering comparisons. Write only one of them.")
    elif smax is not None or savg is not None:
        skey, sval, smode = ("Sample max / blank average", smax, "SampleMaxOverBlankAve") if smax is not None else ("Sample average / blank average", savg, "SampleAveOverBlankAve")
        bf_prop = canonical_prop(schema, BLANK_FILTERING_KEY)[1]
        meaning = f"'{skey}: {sval}' is shorthand for 'Blank filtering: {smode}' with 'Fold change for blank filtering: {sval}'"
        if mode is not None and parse_value(bf_prop, mode).value != smode:
            refuse("blank-filtering-conflict", f"'Blank filtering: {mode}' and '{skey}: {sval}' choose different blank filtering comparisons; {meaning}. Remove one of them.")
        elif fold is not None and float32(parse_double(fold)) != float32(parse_double(sval)):
            refuse("blank-filtering-conflict", f"'Fold change for blank filtering: {fold}' and '{skey}: {sval}' set different fold changes; {meaning}. Remove one of them.")
    # 2. ResolveFilePaths, still in the reader: .NET Framework refuses some paths outright
    for storage in RESOLVED_PATH_STORAGES:
        value = eff.get(storage)
        error = net48_path_error(value) if value else None
        if not error:
            continue
        title = next(p["title"] for p in schema["properties"].values() if p.get("x-msdial-target") == [storage])
        if runtime == "net48":
            refuse("illegal-path-characters", f"'{title}: {value}' stops the Windows build while it resolves the library paths: {error}")
        else:
            report.add("warning", "illegal-path-characters",
                       f"'{title}: {value}': the Windows net48 build refuses this path ('{error}'); the net8 build accepts it and then finds no such file",
                       None, None, refusals.get("illegal-path-characters", {}).get("source"))
    # 3-9. LcmsProcess.Run, in its order and with its messages
    auto = eff.get(S["auto_execute"]) is True
    if auto and eff.get(S["rtc_execute"]) is True:
        refuse("two-rt-corrections", "User-defined RT correction and automatic alignment RT correction cannot be enabled together because that would correct the RT axis twice.")
    if auto and eff.get(S["together"]) is not True:
        refuse("automatic-rt-correction-needs-alignment", "Automatic alignment RT correction requires Together with alignment: True.")
    if preview_unusable is not None:
        refuse("preview-only-unusable", f"'Automatic RT correction preview only: {preview_unusable[1]}' is neither True nor False; the run is refused rather than run in full.", preview_unusable[0])
    if eff.get(S["preview_only"]) is True and not auto:
        refuse("preview-only-needs-execute", "Automatic RT correction preview only requires Execute automatic RT correction for alignment: True.")
    if auto:
        # AutomaticAlignmentRetentionTimeCorrection.ValidateParameter: the first failing check is reported.
        v = eff
        checks = (
            (v[S["ms1_alignment_tolerance"]] > 0, "The MS1 tolerance for alignment must be positive."),
            (v[S["auto_rt_bin"]] > 0, "The RT bin width must be positive."),
            (v[S["auto_match_rt"]] > 0, "The match RT tolerance must be positive."),
            (v[S["auto_min_anchors"]] >= 2, "The minimum anchor count must be 2 or more: a map needs two anchors."),
            (v[S["auto_max_anchors"]] >= v[S["auto_min_anchors"]], "The maximum anchor count must not be below the minimum anchor count."),
            (0 <= v[S["auto_intensity_q"]] <= 1, "The intensity quantile must be between 0 and 1."),
            (0 <= v[S["auto_width_q"]] <= 1, "The maximum peak width quantile must be between 0 and 1."),
            (0 <= v[S["auto_coverage"]] <= 1, "The minimum sample coverage must be between 0 and 1."),
            (0 <= v[S["auto_centrality"]] <= 1, "The reference centrality weight must be between 0 and 1."),
            (v[S["auto_local_window"]] >= 0, "The local support RT window must be 0 or more."),
            (0 <= v[S["auto_anchor_rt_weight"]] <= 1, "The anchor peak selection RT weight must be between 0 and 1."),
        )
        for passed, message in checks:  # NaN fails every check, as in C#
            if not passed:
                refuse("automatic-rt-correction-settings", f"Automatic alignment RT correction settings cannot be used: {message}")
        if eff.get(S["auto_anchor_mode"]) != "Automatic" and not eff.get(S["auto_anchor_library"]):
            refuse("anchor-library-required", "Automatic RT correction anchor library could not be used: Automatic RT correction anchor library file path is required when the anchor mode is UserOnly or Hybrid.")
    if eff.get(S["auto_anchor_library"]) and not (auto and eff.get(S["auto_anchor_mode"]) != "Automatic"):
        reason = "the anchor mode is Automatic" if auto else "'Execute automatic RT correction for alignment' is False"
        report.add("warning", "library-not-used", f"'Automatic RT correction anchor library file path' is set but {reason}, so the library is not used (the Console prints the same warning).")
    if eff.get(S["rtc_execute"]) is True and not eff.get(S["rtc_library"]):
        refuse("rt-correction-library-required", "RT correction library could not be used: Compounds library file path for RT correction is required when Execute RT correction is True.")
    if eff.get(S["rtc_execute"]) is not True and eff.get(S["rtc_library"]):
        report.add("warning", "library-not-used", "'Compounds library file path for RT correction' is set but 'Execute RT correction' is False, so the library is not used (the Console prints the same warning).")


def resolve_path(method_file: Path, value: str, method_folder_only: bool):
    """ConfigParser.ResolvePathFromMethodFile: the method file's folder, then the working directory.
    The annotator settings tables are read from the method file's folder only."""
    expanded = re.sub(r"%([^%]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), value.strip())
    p = Path(expanded)
    if p.is_absolute():
        return [p]
    candidates = [method_file.resolve().parent / p]
    if not method_folder_only:
        candidates.append(Path.cwd() / p)
    return candidates


def check_library_paths(report, schema, eff):
    method = report.path
    for key, prop in schema["properties"].items():
        if "$ref" in prop or prop.get("x-msdial-parser") != "text":
            continue
        storage = prop["x-msdial-target"][0]
        value = eff.get(storage)
        if not value or not PATH_TARGET_RE.search(storage):
            continue
        if any(c.is_file() for c in resolve_path(method, value, storage.startswith("Console."))):
            continue
        if storage == S["rtc_library"] and eff.get(S["rtc_execute"]) is True:
            report.add("refusal", "rt-correction-library-required", f"'{prop['title']}: {value}' does not exist; with Execute RT correction the run is refused.")
        elif storage == S["auto_anchor_library"] and eff.get(S["auto_execute"]) is True and eff.get(S["auto_anchor_mode"]) != "Automatic":
            report.add("refusal", "anchor-library-required", f"'{prop['title']}: {value}' does not exist; the automatic RT correction anchor library could not be used, and the run is refused.")
        else:
            report.add("warning", "missing-file", f"'{prop['title']}: {value}' names no file on this machine (relative paths are looked up beside the method file{'' if storage.startswith('Console.') else ', then in the working directory'}); the run will not find it unless it runs where that file exists")


# ---------------------------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------------------------

def render_text(report: Report, show_info: bool) -> str:
    out = [f"{report.path.name}: MS-DIAL Console {report.schema['x-msdial-release']['version']} ({report.runtime}) LC-MS method file ({report.encoding})"]
    rank = {"refusal": 0, "warning": 1, "info": 2}
    for f in sorted(report.findings, key=lambda f: (rank[f["level"]], f["line"] or 0)):
        if f["level"] == "info" and not show_info:
            continue
        where = f"line {f['line']}" if f["line"] else "file"
        src = f" [{f['source']}]" if f["source"] else ""
        out.append(f"  {f['level'].upper():8} {where:9} {f['code']}: {f['message']}{src}")
    k = report.keys
    out.append(f"  key record (as {report.path.stem}.keys.json will list it): applied {len(k['applied'])}, unrecognised {len(k['unrecognised'])}, "
               f"unusable {len(k['unusable'])}, blank {len(k['blank'])}, repeated {len(k['repeated'])}")
    n_ref = sum(1 for f in report.findings if f["level"] == "refusal")
    n_warn = sum(1 for f in report.findings if f["level"] == "warning")
    verdict = {EXIT_OK: "OK", EXIT_WARNINGS: "WARNINGS: the Console would run, but not exactly as the file reads",
               EXIT_REFUSED: "REFUSED: the Console would stop before processing (it stops at the first refusal)"}[report.exit_code]
    out.append(f"  {n_ref} refusal(s), {n_warn} warning(s): {verdict} (exit {report.exit_code})")
    return "\n".join(out)


def jsonable(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("method_file", type=Path, nargs="+")
    ap.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="default: %(default)s")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    ap.add_argument("--keys-json", action="store_true", help="print only the key record the Console would write (applied, unrecognised, unusable, blank, repeated)")
    ap.add_argument("--instance", action="store_true", help="print the parsed key/value map the schema describes, for an external JSON Schema validator")
    ap.add_argument("--check-paths", action="store_true", help="also check that the files the method names exist (relative to the method file's folder, then the working directory)")
    ap.add_argument("--info", action="store_true", help="also print informational notes")
    ap.add_argument("--runtime", choices=("net8", "net48"), default="net8",
                    help="which build of the release to emulate: net8 (Linux and macOS builds, the Docker image; default) or net48 (the Windows build). They differ only in non-finite numbers")
    args = ap.parse_args(argv)
    try:
        schema = json.loads(args.schema.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"validate_method: cannot read the schema {args.schema}: {error}", file=sys.stderr)
        return EXIT_REFUSED
    worst = EXIT_OK
    results = []
    for path in args.method_file:
        report = check(path, schema, args.check_paths, args.runtime)
        worst = max(worst, report.exit_code)
        if args.keys_json:
            results.append(report.keys)
        elif args.instance:
            results.append({k: jsonable(v) for k, v in report.instance.items()})
        elif args.json:
            results.append({
                "method_file": path.name,
                "schema": schema.get("$id"),
                "release": schema["x-msdial-release"],
                "runtime": report.runtime,
                "encoding": report.encoding,
                "keys": report.keys,
                "findings": report.findings,
                "exit_code": report.exit_code,
            })
        else:
            print(render_text(report, args.info))
    if results:
        print(json.dumps(results[0] if len(results) == 1 else results, indent=2, ensure_ascii=False))
    return worst


if __name__ == "__main__":
    sys.exit(main())
