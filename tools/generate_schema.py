#!/usr/bin/env python3
"""Generate the JSON Schema of the LC-MS method file of one MS-DIAL Console release.

The schema is derived from three inputs, all of the same release:

1. The LC-MS method-file reader, tests/MSDIAL5/MsdialCoreTestApp/Parser/ConfigParser.cs, read
   from a MsdialWorkbench checkout at the release tag (git show TAG:path). Every key, alias,
   value parser, enum subset, range and source line comes from here. Every switch arm of the
   LC-MS reader chain must be classified, or the generator stops: a release that adds a new
   kind of arm needs this script extended, not a schema edited by hand.
2. The template the release itself writes (MSDIALCUI template lcms), kept as
   tests/methods/template-lcms.txt. It supplies the display spelling and the default of every
   key it writes.
3. A reflection dump of the release's parameter object (tools/dump_release_parameters.ps1,
   kept as schema/sources/release-dump-lcms-<version>.json). It supplies the default of every
   key the template does not write, the CLR type behind each key and the member names of every
   enum, and the LBM queries "Searched lipid class" selects from.

The generator cross-checks 2 against 3 and stops on any disagreement other than the two the
template documents (Acquisition type and Searched adduct ions).

Standard library only. See GENERATED.md for the exact regeneration steps.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

CONFIG_PARSER = "tests/MSDIAL5/MsdialCoreTestApp/Parser/ConfigParser.cs"
LCMS_PROCESS = "tests/MSDIAL5/MsdialCoreTestApp/Process/LcmsProcess.cs"
TEMPLATE_SOURCE = "tests/MSDIAL5/MsdialCoreTestApp/Parser/MethodFileTemplate.cs"
AUTO_RT_SOURCE = "src/MSDIAL5/MsdialLcMsApi/Algorithm/Alignment/AutomaticAlignmentRetentionTimeCorrection.cs"
ANCHOR_LIBRARY_SOURCE = "src/MSDIAL5/MsdialLcMsApi/Algorithm/Alignment/AutomaticRtCorrectionUserAnchors.cs"
RT_CORRECTION_SOURCE = "tests/MSDIAL5/MsdialCoreTestApp/Process/RetentionTimeCorrectionProcess.cs"
COMMON_PROCESS_SOURCE = "tests/MSDIAL5/MsdialCoreTestApp/Process/CommonProcess.cs"
SEARCH_PARAMETER_SOURCE = "src/Common/CommonStandard/Parameters/MsRefSearchParameterBase.cs"
ADDUCT_PARSER_SOURCE = "src/Common/CommonStandard/Parser/AdductIonParser.cs"
ADDUCT_ION_SOURCE = "src/Common/CommonStandard/DataObj/Property/AdductIon.cs"
PEAK_ALIGNER_SOURCE = "src/MSDIAL5/MsdialCore/Algorithm/Alignment/PeakAligner.cs"
ISOTOPE_TRACKING_SOURCE = "src/MSDIAL5/MsdialCore/Algorithm/IsotopeTracking.cs"
PARAMETER_BASE_SOURCE = "src/MSDIAL5/MsdialCore/Parameter/ParameterBase.cs"
LIGHT_RUNNER_SOURCE = "tests/MSDIAL5/MsdialCoreTestApp/Process/LcmsAlignmentLightRunner.cs"

# Keys of the side readers LcmsProcess calls for itself. They have no parameter property; the
# reader's fallback is the default.
SIDE_READER_TARGETS = {
    "MspAnnotatorSettingsFilePathLine": "Console.MspAnnotatorSettingsFilePath",
    "TextAnnotatorSettingsFilePathLine": "Console.TextAnnotatorSettingsFilePath",
    "LbmAnnotatorPriorityLine": "Console.LbmAnnotatorPriority",
    "AlignmentLightModeLine": "Console.AlignmentLightMode",
    "DetailedAlignmentProvenanceLine": "Console.DetailedAlignmentProvenance",
    "AnnotationCandidateExportLine": "Console.AnnotationCandidateExport",
    "AutomaticRtCorrectionPreviewOnlyLine": "Console.AutomaticRtCorrectionPreviewOnly",
}

# Computed properties of MsRefSearchParameterBase: the cosine-scale keys write the squared storage.
SQUARE_ROOT_PROPERTIES = {
    "WeightedDotProductCutOff": "SquaredWeightedDotProductCutOff",
    "SimpleDotProductCutOff": "SquaredSimpleDotProductCutOff",
    "ReverseDotProductCutOff": "SquaredReverseDotProductCutOff",
}

# The two template values that are not the parameter object's constructor values; the template
# says why (MethodFileTemplate.cs remarks and TargetAndAcquisition).
TEMPLATE_EFFECTIVE_DEFAULTS = {
    "acquisition type": "The parameter object starts at None and CommonProcess turns None into DDA before anything reads it, so DDA is the default a run uses.",
    "searched adduct ions": "The parameter object starts with no adducts and peak character estimation falls back to [M+H]+ (Positive) or [M-H]- (Negative); the template writes that fallback. With Ion mode: Negative the default is [M-H]-.",
}

# Keys whose setting the release's own template says the Console does not use, and for which no
# consumer was found in the release's LC-MS processing. The citation is the release's own statement.
# Isotope tracking is NOT here: the template leaves it out as not working from the Console, but the
# release runs it (see ISOTOPE_TRACKING_KEYS and isotope_tracking_facts).
NO_EFFECT_NOTES = {
    "target ce": ("Read into the parameter but consulted by no process in this release, in the words of the release's own template source.", TEMPLATE_SOURCE, "Read into the parameter but consulted by no process yet"),
    "corrdec execute": ("CorrDec does not work from the Console in this release, in the words of the release's own template source, which therefore leaves every CorrDec key out.", TEMPLATE_SOURCE, "isotope tracking, CorrDec, the"),
    "isotope text db file path": ("The isotope text DB does not work from the Console in this release, in the words of the release's own template source.", TEMPLATE_SOURCE, "isotope tracking, CorrDec, the"),
    "compounds library file path for target detection": ("Read and then used by no process, in the words of the release's own template source.", TEMPLATE_SOURCE, "target-detection compound list, which is read and then used by no"),
}
# The other CorrDec keys share the note of their switch.
NO_EFFECT_GROUPS = {
    "corrdec execute": re.compile(r"^corrdec "),
}
# The isotope tracking keys. The release's template leaves them out among "the features that do not
# work from the Console yet", but PeakAligner runs isotope tracking when the switch is on; their
# x-msdial-effect says what the code does and keeps the template's words as the template's.
ISOTOPE_TRACKING_KEYS = ("tracking isotope label", "set fully labeled reference file", "non labeled reference id",
                         "fully labeled reference id", "isotope tracking dictionary id")

# Curated notes, keyed by the lower-case canonical key. Each note is checked against the
# extracted key set, so a note about a key this release does not have stops the generator.
NOTES = {
    "ion mode": "Fixes the polarity of the LBM queries \"Searched lipid class\" selects from AT THE LINE where that key is read: write Ion mode before Searched lipid class.",
    "acquisition type": "With a CSV as --input, each row's acquisition_type column wins over this key (CommonProcess.SetProjectProperty assigns this key only to files read from a folder). DIA is not a value: write SWATH or AIF.",
    "machine category": "Overwrites the project's machine category without checking it against the command. An lcms method file has no reason to set it to anything but LCMS.",
    "solvent type": "\"Searched lipid class\" resets the solvent type to CH3COONH4 when it is read: write Solvent type AFTER Searched lipid class.",
    "searched lipid class": "Semicolon-separated entries, each '<LbmClass> <adduct>' separated by exactly one space, for example 'PC [M+H]+;PE [M+H]+'. Reading the key rebuilds the LBM query list from the release's built-in queries of the Ion mode in force at that line, using 'Is private version' as read so far, selects only the listed entries, and resets Solvent type to CH3COONH4. An entry whose class is not an LbmClass name (case-sensitive), whose adduct is malformed, or that has no query for that ion mode is skipped without a word, and a space after ';' makes the class name empty, so that entry is skipped too. The key is always recorded as applied. An entry with an LbmClass name and an adduct whose charge or multimer count the release cannot convert stops the reader (x-msdial-refusals: reader-exception).",
    "is private version": "Selects the laboratory-only LBM queries when \"Searched lipid class\" is read after it.",
    "searched adduct ions": "Comma-separated adduct ions, for example [M+H]+,[M+Na]+. Each entry is trimmed and checked with the release's adduct format check; malformed entries are dropped without a word, and the value is unusable only when no entry is valid. Polarity is not checked against Ion mode. An entry that passes the format check but whose charge or multimer count the release cannot convert (2147483648 or more, or digits other than 0-9) stops the reader (x-msdial-refusals: reader-exception).",
    "exclude mass list": "Semicolon-separated entries, each an m/z and its tolerance in Da separated by ':' or white space, for example '149:0.5; 207:0.5'. Every entry must be two invariant-culture numbers with m/z >= 0 and tolerance >= 0.0001; one bad entry makes the whole value unusable.",
    "minimum peak height": "A whole number. '500.0' is accepted as 500; '500.5' is unusable.",
    "weighted dot product cutoff for msp-based annotation": "SQUARED scale: 0.6 here means a cosine of 0.775. Writes the same setting as 'Square root of weighted dot product cutoff for MSP-based annotation' (cosine scale); the line read last wins.",
    "simple dot product cutoff for msp-based annotation": "SQUARED scale: 0.6 here means a cosine of 0.775. Writes the same setting as 'Square root of simple dot product cutoff for MSP-based annotation' (cosine scale); the line read last wins.",
    "reverse dot product cutoff for msp-based annotation": "SQUARED scale: 0.8 here means a cosine of 0.894. Writes the same setting as 'Square root of reverse dot product cutoff for MSP-based annotation' (cosine scale); the line read last wins.",
    "weighted dot product cutoff for lbm-based annotation": "SQUARED scale (see the MSP key of the same name). Writes the same setting as the 'Square root of ...' key; the line read last wins.",
    "simple dot product cutoff for lbm-based annotation": "SQUARED scale (see the MSP key of the same name). Writes the same setting as the 'Square root of ...' key; the line read last wins.",
    "reverse dot product cutoff for lbm-based annotation": "SQUARED scale (see the MSP key of the same name). Writes the same setting as the 'Square root of ...' key; the line read last wins.",
    "square root of weighted dot product cutoff for msp-based annotation": "Cosine scale, as the GUI shows it. The short alias 'Weighted dot product cutoff' is also on the cosine scale.",
    "square root of simple dot product cutoff for msp-based annotation": "Cosine scale, as the GUI shows it.",
    "square root of reverse dot product cutoff for msp-based annotation": "Cosine scale, as the GUI shows it.",
    "mass accuracy": "Writes the same setting as 'MS1 tolerance for centroid'; the line read last wins, and two different spellings are not reported as repeated.",
    "blank filtering": "Unlike the older enum keys, a value that is not a member name or a defined integer code is unusable. The run is REFUSED when 'Sample max / blank average' or 'Sample average / blank average' names a different comparison.",
    "fold change for blank filtering": "The run is REFUSED when a shorthand key ('Sample max / blank average', 'Sample average / blank average') sets a different fold change.",
    "sample max / blank average": "Shorthand for 'Blank filtering: SampleMaxOverBlankAve' with 'Fold change for blank filtering: <value>'. The run is REFUSED when the file also writes 'Sample average / blank average' (even with the same value), a different 'Blank filtering', or a different 'Fold change for blank filtering'.",
    "sample average / blank average": "Shorthand for 'Blank filtering: SampleAveOverBlankAve' with 'Fold change for blank filtering: <value>'. The run is REFUSED when the file also writes 'Sample max / blank average' (even with the same value), a different 'Blank filtering', or a different 'Fold change for blank filtering'.",
    "smoothing method": "Read with Enum.TryParse: a member name in any letter case or an integer code. An unknown name is recorded as applied and the default is kept without a word; an integer code that names no member is stored as it is.",
    "rt correction peak selection mode": "Read with Enum.TryParse: a member name in any letter case or an integer code. An unknown name is recorded as applied and the default is kept without a word; an integer code that names no member is stored as it is.",
    "execute rt correction": "Cannot be combined with 'Execute automatic RT correction for alignment' (the run is REFUSED). When True, 'Compounds library file path for RT correction' is required (the run is REFUSED when it is blank, missing or holds no enabled standard).",
    "execute automatic rt correction for alignment": "When True the run is REFUSED unless 'Together with alignment' is True and 'Execute RT correction' is False, and unless the automatic RT correction settings pass the release's range check (see x-msdial-refusals).",
    "automatic rt correction anchor library file path": "Required when the anchor mode is UserOnly or Hybrid and automatic RT correction is executed (the run is REFUSED when it is blank or the file is missing).",
    "automatic rt correction preview only": "Any line of this key that is neither True nor False REFUSES the run, even when a later line is usable. True requires 'Execute automatic RT correction for alignment: True'.",
    "lipid rt check": "Auto, True or False in any letter case. Auto runs the check when Target omics is Lipidomics; True does not make it run for another target omics.",
    "msp annotator settings file path": "A tab-separated table whose usable rows replace 'MSP file path'. Its own columns are outside this schema; some of its values refuse the run. Resolved against the method file's folder only, without environment expansion; on the Windows net48 build a double quote, <, >, | or a control character in the path refuses the run.",
    "text annotator settings file path": "Resolved against the method file's folder only, without environment expansion; on the Windows net48 build a double quote, <, >, | or a control character in the path refuses the run, after the analysis files are listed.",
    "msp file path": "A missing library file is skipped without a word in LC-MS. Relative paths are resolved against the method file's folder, then the working directory.",
    "lbm file path": "A missing library file is skipped without a word in LC-MS. Relative paths are resolved against the method file's folder, then the working directory.",
    "text db file path": "A missing library file is skipped without a word in LC-MS. Relative paths are resolved against the method file's folder, then the working directory.",
}


# ---------------------------------------------------------------------------------------------
# Reading C# source
# ---------------------------------------------------------------------------------------------

def git_show(repo: Path, ref: str, path: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], check=True,
                         capture_output=True)
    return out.stdout.decode("utf-8-sig")


def git_commit(repo: Path, ref: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", f"{ref}^{{commit}}"], check=True,
                         capture_output=True, text=True)
    return out.stdout.strip()


def mask_comments(text: str) -> str:
    """Replace comments by spaces of the same length; keep strings and char literals."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
        elif c == "@" and i + 1 < n and text[i + 1] == '"':
            i += 2
            while i < n:
                if text[i] == '"' and i + 1 < n and text[i + 1] == '"':
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
        elif c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
        elif c == "'":
            # char literal: 'x', '\x', '"'
            if i + 2 < n and text[i + 1] == "\\":
                j = text.find("'", i + 2)
                i = j + 1
            elif i + 2 < n and text[i + 2] == "'":
                i += 3
            else:
                i += 1
        else:
            i += 1
    return "".join(out)


def blank_strings(masked: str) -> str:
    """Replace string and char literal contents by spaces (for brace matching)."""
    out = list(masked)
    i, n = 0, len(masked)
    while i < n:
        c = masked[i]
        if c == "@" and i + 1 < n and masked[i + 1] == '"':
            i += 2
            while i < n:
                if masked[i] == '"' and i + 1 < n and masked[i + 1] == '"':
                    out[i] = out[i + 1] = " "
                    i += 2
                elif masked[i] == '"':
                    i += 1
                    break
                else:
                    if out[i] != "\n":
                        out[i] = " "
                    i += 1
        elif c == '"':
            i += 1
            while i < n and masked[i] != '"':
                step = 2 if masked[i] == "\\" else 1
                for k in range(i, min(i + step, n)):
                    out[k] = " "
                i += step
            i += 1
        elif c == "'":
            if i + 2 < n and masked[i + 1] == "\\":
                j = masked.find("'", i + 2)
                for k in range(i + 1, j):
                    out[k] = " "
                i = j + 1
            elif i + 2 < n and masked[i + 2] == "'":
                out[i + 1] = " "
                i += 3
            else:
                i += 1
        else:
            i += 1
    return "".join(out)


def match_brace(code: str, open_index: int) -> int:
    assert code[open_index] == "{", code[open_index:open_index + 40]
    depth = 0
    for i in range(open_index, len(code)):
        if code[i] == "{":
            depth += 1
        elif code[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("unbalanced braces")


class Source:
    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text
        self.masked = mask_comments(text)
        self.code = blank_strings(self.masked)
        self._line_starts = [0]
        for m in re.finditer("\n", text):
            self._line_starts.append(m.end())

    def line_of(self, offset: int) -> int:
        lo, hi = 0, len(self._line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._line_starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def cite(self, offset: int) -> str:
        return f"{self.path}:{self.line_of(offset)}"

    def function_body(self, name: str) -> tuple[int, int]:
        m = re.search(r"\b(?:private|public|internal)\s+static\s+[^;{=()]*?\b" + re.escape(name) + r"\s*(?:<[^>]*>)?\s*\(", self.code)
        if not m:
            raise SystemExit(f"generate_schema: function {name} not found in {self.path}")
        start = self.code.index("{", m.end())
        return start, match_brace(self.code, start)

    def field_initializer(self, name: str) -> tuple[int, int]:
        m = re.search(r"\b" + re.escape(name) + r"\s*=\s*\{", self.code)
        if not m:
            raise SystemExit(f"generate_schema: field {name} not found in {self.path}")
        start = m.end() - 1
        return start, match_brace(self.code, start)

    def find_line(self, snippet: str) -> str:
        index = self.text.find(snippet)
        if index < 0:
            raise SystemExit(f"generate_schema: '{snippet}' not found in {self.path}; the release changed, extend the generator")
        return self.cite(index)


def isotope_tracking_facts(sources: dict) -> dict:
    """What the release does with the isotope tracking keys, each statement tied to the source line
    that shows it. Stops when a line it relies on has moved or changed."""
    pa, it, pb = sources["PeakAligner"], sources["IsotopeTracking"], sources["ParameterBase"]
    lp, lr, tm = sources["LcmsProcess"], sources["LightRunner"], sources["MethodFileTemplate"]
    runs_at = pa.find_line("if (Param.TrackingIsotopeLabels) {")
    pa.find_line("IsotopeTracking.SetIsotopeTrackingID(container, Param, MspDB, null);")
    aligner_at = lp.find_line("var aligner = factory.CreatePeakAligner();")
    if "IsotopeTracking" in lr.code or "TrackingIsotopeLabels" in lr.code:
        raise SystemExit("generate_schema: the alignment light mode runner now refers to isotope tracking; review isotope_tracking_facts")
    selected_at = it.find_line("var labelMassDiff = isotopeLabel.IsotopeElements[isotopeLabel.SelectedID].MassDifference;")
    clears_at = it.find_line("if (spot.RepresentativeFileID != param.NonLabeledReferenceID) {")
    it.find_line("setDefaultCompoundInformation(spot);")
    it.find_line("alignmentSpot.MatchResults.ClearResults();")
    fully_at = it.find_line("if (param.SetFullyLabeledReferenceFile && param.FullyLabeledReferenceID >= 0) {")
    non_index_at = it.find_line("AlignedPeakProperties[param.NonLabeledReferenceID]")
    labeled_index_at = it.find_line("AlignedPeakProperties[labeledID]")
    start = pb.code.index("public class IsotopeTrackingDictionary {")
    ctor = pb.code.index("public IsotopeTrackingDictionary() {", start)
    body_end = match_brace(pb.code, pb.code.index("{", ctor))
    elements = re.findall(r'ElementName = "([^"]+)"', pb.text[ctor:body_end])
    if not elements:
        raise SystemExit("generate_schema: no isotope dictionary elements found in ParameterBase.cs")
    dictionary_at = pb.cite(ctor)
    template_at = tm.find_line("isotope tracking, CorrDec, the")
    template_words = ("The release's template leaves the isotope tracking keys out, listing isotope tracking among "
                      "'the features that do not work from the Console yet'.")
    listed = ", ".join(f"{i} = {name}" for i, name in enumerate(elements))
    last = len(elements) - 1
    common = OrderedDict([("read_but_unused", False), ("template_statement", template_words), ("template_source", template_at)])

    def effect(used_when, statement, source, **extra):
        e = OrderedDict(common)
        e["used_when"] = used_when
        e["statement"] = statement
        e["source"] = source
        e.update(extra)
        return e

    when_tracking = "'Tracking isotope label: True', 'Together with alignment: True' and 'Alignment light mode: False'"
    when_fully = "'Tracking isotope label: True', 'Set fully labeled reference file: True', 'Together with alignment: True' and 'Alignment light mode: False'"
    return {
        "tracking isotope label": effect(
            "'Together with alignment: True' and 'Alignment light mode: False' (both the default)",
            "The release runs isotope tracking although its template calls it unsupported: when the run aligns "
            f"without Alignment light mode, the aligner ({aligner_at}) tracks isotope labels on the aligned spots before they "
            f"are saved and exported ({runs_at}). Tracking clears the annotation of every aligned spot whose representative "
            f"file is not the one 'Non labeled reference ID' names ({clears_at}) and assigns each spot an isotope parent and "
            f"label count. An 'Isotope tracking dictionary ID' outside 0 to {last} makes alignment fail with an index error, "
            "and so can a reference ID that names no analysis file. Alignment light mode does not run it.",
            runs_at),
        "set fully labeled reference file": effect(
            when_tracking,
            "Makes isotope tracking also read the peaks of the file 'Fully labeled reference ID' names. No effect unless "
            "'Tracking isotope label' is True.",
            fully_at),
        "non labeled reference id": effect(
            when_tracking,
            "The analysis file without label, as its index in the order the run reads the files (0 is the first). Isotope "
            "tracking keeps annotations only for spots this file represents and reads its peaks; an index that names no "
            "analysis file can make alignment fail with an index error. No effect unless 'Tracking isotope label' is True.",
            clears_at,
            index_used_at=non_index_at),
        "fully labeled reference id": effect(
            when_fully,
            "The fully labelled analysis file, as its index in the order the run reads the files (0 is the first); an "
            "index that names no analysis file can make alignment fail with an index error. No effect unless 'Tracking "
            "isotope label' and 'Set fully labeled reference file' are True.",
            fully_at,
            index_used_at=labeled_index_at),
        "isotope tracking dictionary id": effect(
            when_tracking,
            f"Selects the label of the release's isotope dictionary ({listed}). Isotope tracking reads it first, so any "
            "other number makes alignment fail with an index error. No effect unless 'Tracking isotope label' is True.",
            selected_at,
            dictionary_source=dictionary_at),
        "_valid": {
            "isotope tracking dictionary id": OrderedDict([("minimum", 0), ("maximum", last), ("source", dictionary_at)]),
            "non labeled reference id": OrderedDict([("minimum", 0), ("below", "the number of analysis files")]),
            "fully labeled reference id": OrderedDict([("minimum", 0), ("below", "the number of analysis files")]),
        },
    }


# ---------------------------------------------------------------------------------------------
# Extracting the LC-MS reader
# ---------------------------------------------------------------------------------------------

class Arm:
    def __init__(self, labels, label_offsets, body, body_offset, function):
        self.labels = labels
        self.label_offsets = label_offsets
        self.body = body
        self.body_offset = body_offset
        self.function = function
        self.kind = None
        self.targets: list[str] = []
        self.enum_type = None
        self.literals: list[str] = []
        self.case_sensitive_literals = False
        self.minimum = None
        self.maximum = None
        self.exclusive_minimum = None
        self.integer_codes = False


def switch_arms(src: Source, function: str) -> list[Arm]:
    start, end = src.function_body(function)
    code = src.code
    m = re.compile(r"\bswitch\s*\(").search(code, start, end)
    if not m:
        raise SystemExit(f"generate_schema: no switch in {function}")
    open_index = code.index("{", m.end())
    close_index = match_brace(code, open_index)
    label_re = re.compile(r"\bcase\s+\"((?:[^\"\\]|\\.)*)\"\s*:|\bdefault\s*:")
    labels = [(lm.start(), lm.end(), lm.group(1)) for lm in label_re.finditer(src.masked, open_index, close_index)]
    arms: list[Arm] = []
    group: list[tuple[int, int, str | None]] = []
    for index, (ls, le, label) in enumerate(labels):
        group.append((ls, le, label))
        next_start = labels[index + 1][0] if index + 1 < len(labels) else close_index
        between = src.masked[le:next_start]
        if index + 1 < len(labels) and between.strip() == "":
            continue
        body = src.masked[le:next_start]
        names = [g[2] for g in group if g[2] is not None]
        if names:
            arms.append(Arm(names, [g[0] for g in group if g[2] is not None], body, le, function))
        group = []
    return arms


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def classify(arm: Arm, target_prefix: str | None) -> None:
    b = collapse(re.sub(r"#pragma[^\n]*", " ", arm.body))
    label = arm.labels[0]

    def targets(expr: str, owner: str = r"(?:param|target)") -> list[str]:
        found = re.findall(owner + r"\.([\w.]+)\s*=(?!=)", expr)
        if target_prefix:
            found = [f"{target_prefix}.{t}" for t in found]
        return found

    if label == "searched lipid class":
        for needle in ("GetLbmQueries", "Split(';')", "Split(' ')", "Enum.IsDefined(typeof(LbmClass)", "n.IonMode == param.IonMode",
                       "SolventType = SolventType.CH3COONH4", "isLabUseOnly: param.IsLabPrivate", "AdductIon.GetAdductIon(adducttype)"):
            if needle not in b:
                raise SystemExit(f"generate_schema: 'searched lipid class' arm changed ({needle} missing); review it")
        arm.kind, arm.targets = "lipid-class-list", ["LipidQueryContainer"]
        return
    m = re.fullmatch(r"if \(string\.Equals\(value, \"auto\", StringComparison\.OrdinalIgnoreCase\)\) \{ return Assign<bool\?>\(null, v => target\.(\w+) = v\); \} return TrueOrFalse\(value, v => target\.\1 = v\);", b)
    if m:
        arm.kind, arm.targets = "auto-or-boolean", targets(b)[:1]
        return
    m = re.fullmatch(r"return (Number|Count)\((?:valueLower|value), v => (.*)\);", b)
    if m:
        arm.kind = "number" if m.group(1) == "Number" else "count"
        lam = m.group(2)
        arm.targets = targets(lam)
        throws = re.findall(r"if \(([^)]*)\) throw", lam)
        for cond in throws:
            if cond == "v < 0d || v > 1d":
                arm.minimum, arm.maximum = 0, 1
            elif cond == "v <= 0":
                arm.minimum = 1
            else:
                raise SystemExit(f"generate_schema: unknown range check '{cond}' in '{label}'")
        if not arm.targets:
            raise SystemExit(f"generate_schema: no target in '{label}'")
        return
    m = re.fullmatch(r"return TrueOrFalse\((?:valueLower|value), (?:v => (?:param|target)\.([\w.]+) = v|assign)\);", b)
    if m:
        arm.kind = "boolean"
        arm.targets = targets(b) or [SIDE_READER_TARGETS[arm.function]]
        return
    m = re.fullmatch(r"return Named<(\w+)>\(value, v => (?:param|target)\.([\w.]+) = v\);", b)
    if m:
        arm.kind, arm.enum_type, arm.targets = "named-enum", m.group(1), targets(b)
        return
    m = re.fullmatch(r"return AnchorMode\(value, v => param\.([\w.]+) = v\);", b)
    if m:
        arm.kind, arm.targets = "anchor-mode", targets(b)
        return
    m = re.fullmatch(r"return Assign\(value, (?:v => param\.([\w.]+) = v|assign)\);", b)
    if m:
        arm.kind = "text"
        arm.targets = targets(b) or [SIDE_READER_TARGETS[arm.function]]
        return
    m = re.fullmatch(r"param\.([\w.]+) = value; return true;", b)
    if m:
        arm.kind, arm.targets = "text", targets(b)
        return
    m = re.fullmatch(r"if \(((?:valueLower|value) == \"[^\"]*\"(?: \|\| (?:valueLower|value) == \"[^\"]*\")*)\) (param\.[\w.]+ = [^;]+;) return true;", b)
    if m:
        cond = m.group(1)
        variables = set(re.findall(r"(valueLower|value) ==", cond))
        if len(variables) != 1:
            raise SystemExit(f"generate_schema: mixed comparison in '{label}'")
        arm.kind = "legacy-enum"
        arm.case_sensitive_literals = variables == {"value"}
        arm.literals = re.findall(r"== \"([^\"]*)\"", cond)
        arm.targets = targets(m.group(2))
        em = re.search(r"\((\w+)\)Enum\.Parse\(typeof\((\w+)\)", m.group(2)) or re.search(r"= (\w+)\.\w+;", m.group(2))
        arm.enum_type = em.group(1)
        return
    m = re.fullmatch(r"if \(Enum\.TryParse\((?:valueLower|value), true, out (\w+) (\w+)\)\) param\.([\w.]+) = \2; return true;", b)
    if m:
        arm.kind, arm.enum_type, arm.targets, arm.integer_codes = "enum-tryparse-ignored", m.group(1), targets(b), True
        return
    m = re.fullmatch(r"return Enum\.TryParse\(value, true, out (\w+) (\w+)\) && Enum\.IsDefined\(typeof\(\1\), \2\) \? Assign\(\2, v => param\.([\w.]+) = v\) : MethodKeyOutcome\.UnusableValue;", b)
    if m:
        arm.kind, arm.enum_type, arm.targets, arm.integer_codes = "enum-tryparse-defined", m.group(1), targets(b), True
        return
    m = re.fullmatch(r"return SearchedAdductIons\(value, adducts => param\.([\w.]+) = adducts\);", b)
    if m:
        arm.kind, arm.targets = "adduct-list", targets(b)
        return
    m = re.fullmatch(r"return ExcludedMasses\(value, list => param\.([\w.]+) = list\);", b)
    if m:
        arm.kind, arm.targets = "excluded-mass-list", targets(b)
        return
    m = re.fullmatch(r"return int\.TryParse\(value, out var (\w+)\) \? Assign\(\1, assign\) : MethodKeyOutcome\.UnusableValue;", b)
    if m:
        arm.kind, arm.targets = "int", [SIDE_READER_TARGETS[arm.function]]
        return
    raise SystemExit(f"generate_schema: unclassified arm {arm.labels} in {arm.function}: {b[:300]}")


def extract_lcms_reader(src: Source) -> tuple[list[Arm], dict]:
    start, end = src.function_body("ReadForLcmsParameter")
    body = collapse(src.code[start:end])
    expected = ("new StreamReader(filepath, Encoding.ASCII)",
                "Either(ReadCommonParameter(param, method, value), () => Either(ExcludedMassListLine(param, method, value), () => ReadLcmsConsoleParameter(param, method, value)))",
                "keys.Report(filepath)")
    for needle in expected:
        if needle not in body:
            raise SystemExit(f"generate_schema: ReadForLcmsParameter changed ({needle} missing); review the reader chain")
    chain_cite = src.cite(start)
    ls, le = src.field_initializer("LcmsConsoleLines")
    entries = re.findall(r"\(param, method, value\) => (\w+)\(([^;]*?)\),?\s*(?=\(param|\})", src.code[ls:le + 1])
    if not entries:
        raise SystemExit("generate_schema: LcmsConsoleLines not understood")
    arms: list[Arm] = []
    for arm in switch_arms(src, "ReadCommonParameter"):
        classify(arm, None)
        arms.append(arm)
    for arm in switch_arms(src, "ExcludedMassListLine"):
        classify(arm, None)
        arms.append(arm)
    for function, args in entries:
        prefix = None
        pm = re.match(r"param\.(\w+), method, value", args)
        if pm:
            prefix = pm.group(1)
        elif not re.match(r"method, value, _ => \{ ?\}", args):
            raise SystemExit(f"generate_schema: LcmsConsoleLines entry {function}({args}) not understood")
        for arm in switch_arms(src, function):
            classify(arm, prefix)
            arms.append(arm)
    # side-reader fallbacks
    fallbacks = {}
    for fm in re.finditer(r"ReadLast\(filepath, (false|true|\d+|string\.Empty), (\w+Line)\)", src.code):
        value = {"false": False, "true": True, "string.Empty": ""}.get(fm.group(1), None)
        if value is None:
            value = int(fm.group(1))
        fallbacks[SIDE_READER_TARGETS[fm.group(2)]] = (value, src.cite(fm.start()))
    ps, pe = src.function_body("ReadAutomaticRtCorrectionPreviewOnly")
    if "var result = false;" not in src.code[ps:pe] and "var result = false;" not in src.code[ps:]:
        raise SystemExit("generate_schema: preview-only fallback changed")
    fallbacks["Console.AutomaticRtCorrectionPreviewOnly"] = (False, src.find_line("var result = false;"))
    meta = {"chain": chain_cite, "side_lines": [f for f, _ in entries], "fallbacks": fallbacks}
    return arms, meta


# ---------------------------------------------------------------------------------------------
# Template (written by the release) and line reading
# ---------------------------------------------------------------------------------------------

def read_method_lines(text: str):
    """The Console's readFieldValues, line by line (ConfigParser.cs readFieldValues)."""
    for raw in re.split(r"\r\n|\r|\n", text):
        if len(raw) < 2 or raw.lstrip().startswith("#"):
            continue
        idx = [i for i in (raw.find(":"), raw.find("=")) if i >= 0]
        if not idx:
            continue
        sep = min(idx)
        key, value = raw[:sep].strip(), raw[sep + 1:].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].strip()
        yield key, value


def float32(text: str) -> float:
    return struct.unpack("f", struct.pack("f", float(text)))[0]


# ---------------------------------------------------------------------------------------------
# Building the schema
# ---------------------------------------------------------------------------------------------

ACRONYMS = {"ms1", "ms2", "rt", "ri", "ccs", "lbm", "msp", "id", "db", "tada", "ms", "ce", "mad", "corrdec"}
ACRONYM_SPELLING = {"corrdec": "CorrDec"}


def title_of(label: str) -> str:
    words = label.split(" ")
    out = []
    for i, w in enumerate(words):
        parts = w.split("-")
        fixed = []
        for p in parts:
            core = p.strip("()")
            if core in ACRONYM_SPELLING:
                rep = ACRONYM_SPELLING[core]
            elif core in ACRONYMS:
                rep = core.upper()
            elif core == "text" and len(parts) > 1:
                rep = "Text"
            else:
                rep = core
            fixed.append(p.replace(core, rep, 1) if core else p)
        word = "-".join(fixed)
        if i == 0:
            word = word[:1].upper() + word[1:]
        out.append(word)
    return " ".join(out)


def clr_name(name: str) -> str:
    """System.Collections.Generic.List`1[[X, asm...]] -> System.Collections.Generic.List<X>"""
    m = re.fullmatch(r"([\w.]+)`\d+\[\[([\w.]+),[^\]]*\]\]", name)
    return f"{m.group(1)}<{m.group(2)}>" if m else name


def json_pointer(key: str) -> str:
    return "#/properties/" + key.replace("~", "~0").replace("/", "~1")


def storage_of(target: str) -> str:
    head, _, last = target.rpartition(".")
    if last in SQUARE_ROOT_PROPERTIES:
        return (head + "." if head else "") + SQUARE_ROOT_PROPERTIES[last]
    return target


def typed_default(kind: str, text: str, dump_entry: dict | None, enum_names: list[str] | None):
    if kind in ("number",):
        return json_number(text)
    if kind in ("count", "int"):
        return int(round(float(text)))
    if kind == "boolean":
        return text.lower() == "true"
    if kind == "auto-or-boolean":
        return "Auto" if text.lower() == "auto" else text.lower() == "true"
    if kind in ("named-enum", "anchor-mode", "legacy-enum", "enum-tryparse-ignored", "enum-tryparse-defined"):
        for name in enum_names or []:
            if name.lower() == text.lower():
                return name
        return text
    return text


def json_number(text: str):
    value = float(text)
    if value.is_integer() and "e" not in text.lower() and "." not in text:
        return int(value)
    if value.is_integer():
        return int(value)
    # shortest repr of the float32 value
    for digits in range(1, 18):
        candidate = float(f"{value:.{digits}g}")
        if float32(repr(candidate)) == float32(text):
            return candidate
    return value


def build_schema(arms: list[Arm], meta: dict, template_text: str, dump: dict, sources: dict, release: dict) -> dict:
    cp = sources["ConfigParser"]
    tmpl_pairs = list(read_method_lines(template_text))
    tmpl = OrderedDict()
    for k, v in tmpl_pairs:
        tmpl[k.lower()] = (k, v)
    dump_targets = dump["targets"]

    # canonical spelling per arm
    canonical_of = {}
    arm_of = {}
    for arm in arms:
        in_tmpl = [l for l in arm.labels if l in tmpl]
        if len(in_tmpl) > 1:
            raise SystemExit(f"generate_schema: template writes two aliases of {arm.labels}")
        canonical = in_tmpl[0] if in_tmpl else arm.labels[0]
        for l in arm.labels:
            if l in arm_of:
                raise SystemExit(f"generate_schema: label '{l}' claimed twice")
            arm_of[l] = arm
            canonical_of[l] = canonical
    for k in tmpl:
        if k not in arm_of:
            raise SystemExit(f"generate_schema: the template writes '{k}', which the LC-MS reader does not recognise")
    for key in list(NOTES) + list(NO_EFFECT_NOTES) + list(TEMPLATE_EFFECTIVE_DEFAULTS) + list(ISOTOPE_TRACKING_KEYS):
        if key not in arm_of:
            raise SystemExit(f"generate_schema: curated note for '{key}', which this release does not have")
    isotope = isotope_tracking_facts(sources)

    # storage groups
    storage_keys: dict[str, list[str]] = {}
    for arm in arms:
        canonical = canonical_of[arm.labels[0]]
        for t in arm.targets:
            storage_keys.setdefault(storage_of(t), [])
            if canonical not in storage_keys[storage_of(t)]:
                storage_keys[storage_of(t)].append(canonical)

    properties = OrderedDict()
    mismatches = []
    ordered_arms = sorted(arms, key=lambda a: (0, list(tmpl).index(canonical_of[a.labels[0]])) if canonical_of[a.labels[0]] in tmpl else (1, a.label_offsets[0]))
    for arm in ordered_arms:
        canonical = canonical_of[arm.labels[0]]
        target = arm.targets[0] if arm.targets else None
        dump_entry = dump_targets.get(target) if target else None
        enum_names = None
        enum_values = None
        if arm.kind in ("named-enum", "anchor-mode", "legacy-enum", "enum-tryparse-ignored", "enum-tryparse-defined"):
            if not dump_entry or "enum_names" not in dump_entry:
                raise SystemExit(f"generate_schema: no enum names dumped for {target}")
            enum_names = list(dump_entry["enum_names"])
            enum_values = list(dump_entry["enum_values"])
            if arm.enum_type and dump_entry["clr_type"].rsplit(".", 1)[-1] != arm.enum_type:
                raise SystemExit(f"generate_schema: {canonical}: source parses {arm.enum_type}, property is {dump_entry['clr_type']}")
        p = OrderedDict()
        p["title"] = tmpl[canonical][0] if canonical in tmpl else title_of(canonical)
        desc = []
        accepted = None
        if arm.kind == "number":
            p["type"] = "number"
            desc.append("A number in the invariant culture ('.' as decimal separator; exponent allowed).")
        elif arm.kind == "count":
            p["type"] = "integer"
            desc.append("A whole number; a real number naming a whole number ('5.0') is accepted.")
        elif arm.kind == "int":
            p["type"] = "integer"
            desc.append("An integer (int.TryParse); '2.0' is unusable.")
        elif arm.kind == "boolean":
            p["type"] = "boolean"
            desc.append("True or False in any letter case; anything else ('yes', '1') is unusable.")
        elif arm.kind == "auto-or-boolean":
            p["anyOf"] = [{"type": "boolean"}, {"const": "Auto"}]
        elif arm.kind in ("named-enum", "anchor-mode"):
            p["type"] = "string"
            p["enum"] = enum_names
            desc.append("One of the names in any letter case; a number or another name is unusable." + (" '_' and spaces are removed first, so 'user only' reads as UserOnly." if arm.kind == "anchor-mode" else ""))
        elif arm.kind == "legacy-enum":
            p["type"] = "string"
            lower_names = {n.lower(): n for n in enum_names}
            accepted = []
            for lit in arm.literals:
                name = lower_names.get(lit.lower())
                if name is None:
                    raise SystemExit(f"generate_schema: {canonical}: literal {lit} is not a member of {target}")
                accepted.append(name)
            p["enum"] = accepted
            ignored = [n for n in enum_names if n not in accepted]
            if arm.case_sensitive_literals:
                desc.append("Compared CASE-SENSITIVELY with exactly these spellings.")
            else:
                desc.append("Compared in any letter case.")
            desc.append("Any other value is recorded as APPLIED in the key record while the default is kept, without a word"
                        + (f" (this includes the enum's other members: {', '.join(ignored)})." if ignored else "."))
        elif arm.kind in ("enum-tryparse-ignored", "enum-tryparse-defined"):
            p["type"] = "string"
            p["enum"] = enum_names
            codes = ", ".join(f"{v} = {n}" for n, v in zip(enum_names, enum_values))
            desc.append(f"Integer codes are also accepted ({codes}).")
        elif arm.kind in ("text",):
            p["type"] = "string"
        elif arm.kind in ("adduct-list", "excluded-mass-list", "lipid-class-list"):
            p["type"] = "string"
        else:
            raise SystemExit(f"generate_schema: no schema for kind {arm.kind}")
        if arm.minimum is not None:
            p["minimum"] = arm.minimum
        if arm.maximum is not None:
            p["maximum"] = arm.maximum
        if arm.minimum is not None or arm.maximum is not None:
            if arm.maximum is not None:
                desc.append(f"A value outside [{arm.minimum}, {arm.maximum}] is unusable (NaN passes the release's check).")
            else:
                desc.append(f"A value below {arm.minimum} is unusable.")

        # default
        default_note = None
        if canonical in tmpl:
            text = tmpl[canonical][1]
            default = typed_default(arm.kind, text, dump_entry, enum_names) if text != "" else ""
            default_source = "template"
            # cross-check against the parameter object
            if target and target.startswith("Console."):
                fb = meta["fallbacks"][target][0]
                if str(fb).lower() != str(default).lower() and not (fb == "" and default == ""):
                    mismatches.append((canonical, default, fb))
            elif dump_entry is not None and text != "":
                dv = dump_entry["value"]
                same = True
                if arm.kind == "number":
                    same = float32(dv) == float32(text)
                elif arm.kind in ("count", "int"):
                    same = int(round(float(dv))) == int(round(float(text)))
                elif arm.kind == "boolean":
                    same = dv.lower() == text.lower()
                elif enum_names:
                    same = dv.lower() == text.lower()
                elif arm.kind == "auto-or-boolean":
                    same = (dv is None and text.lower() == "auto") or (dv is not None and dv.lower() == text.lower())
                else:
                    same = dv == text
                if not same:
                    if canonical in TEMPLATE_EFFECTIVE_DEFAULTS:
                        default_note = TEMPLATE_EFFECTIVE_DEFAULTS[canonical] + f" (constructor value: {dv if dump_entry['value_kind'] != 'collection' else 'an empty list'})"
                    else:
                        mismatches.append((canonical, text, dv))
        else:
            default_source = "parameter object"
            if target and target.startswith("Console."):
                default = meta["fallbacks"][target][0]
                default_source = "side reader fallback"
            elif arm.kind == "lipid-class-list" or len(arm.targets) > 1:
                # Shorthand keys and the lipid query list have no value of their own when absent.
                default = None
            elif dump_entry is None:
                raise SystemExit(f"generate_schema: no dump for {target}")
            else:
                dv, vk = dump_entry["value"], dump_entry["value_kind"]
                if vk in ("null",):
                    default = "" if arm.kind == "text" else ("Auto" if arm.kind == "auto-or-boolean" else None)
                elif vk == "collection":
                    default = ""
                else:
                    default = typed_default(arm.kind, dv, dump_entry, enum_names)
                    if arm.kind in ("number",) and dump_entry["clr_type"] in ("System.Single", "System.Double"):
                        default = json_number(dv)
        if default is not None:
            p["default"] = default
        p["x-msdial-default-source"] = default_source if default is not None else "none: the key has no value of its own when absent"
        if default_note:
            desc.append("Default: " + default_note)
        if arm.kind == "lipid-class-list":
            desc.append(f"When the key is absent, the release's built-in selection applies ({dump['default_lipid_query_selection_count']} of {dump['default_lipid_query_count']} queries selected, solvent {dump['default_solvent_type']}).")

        note = NOTES.get(canonical)
        if note:
            desc.append(note)
        no_effect = None
        if canonical in NO_EFFECT_NOTES:
            no_effect = canonical
        else:
            for head, pattern in NO_EFFECT_GROUPS.items():
                if pattern.search(canonical):
                    no_effect = head
        if no_effect:
            text_, path_, snippet_ = NO_EFFECT_NOTES[no_effect]
            p["x-msdial-effect"] = {"read_but_unused": True, "statement": text_, "source": sources["MethodFileTemplate"].find_line(snippet_)}
        if canonical in ISOTOPE_TRACKING_KEYS:
            if no_effect:
                raise SystemExit(f"generate_schema: {canonical} is both an isotope tracking key and a no-effect key")
            p["x-msdial-effect"] = isotope[canonical]
            desc.append(isotope[canonical]["statement"])
            if canonical in isotope["_valid"]:
                p["x-msdial-valid-when-used"] = isotope["_valid"][canonical]
        others = [k for k in storage_keys.get(storage_of(target), []) if k != canonical] if target else []
        if others and arm.kind != "lipid-class-list" and canonical not in ("blank filtering", "fold change for blank filtering", "sample max / blank average", "sample average / blank average"):
            p["x-msdial-same-setting-as"] = others
        p["description"] = " ".join(desc)
        p["x-msdial-parser"] = arm.kind
        p["x-msdial-on-invalid"] = {
            "number": "unusable", "count": "unusable", "int": "unusable", "boolean": "unusable",
            "named-enum": "unusable", "anchor-mode": "unusable", "enum-tryparse-defined": "unusable",
            "excluded-mass-list": "unusable", "auto-or-boolean": "unusable",
            "legacy-enum": "ignored", "enum-tryparse-ignored": "ignored",
            "adduct-list": "entries-dropped", "lipid-class-list": "entries-skipped", "text": "none",
        }[arm.kind]
        if accepted is not None:
            p["x-msdial-accepted-spellings"] = arm.literals
            p["x-msdial-case-sensitive-values"] = arm.case_sensitive_literals
        if arm.integer_codes:
            p["x-msdial-integer-codes"] = OrderedDict((str(v), n) for n, v in zip(enum_names, enum_values))
        p["x-msdial-target"] = [storage_of(t) for t in arm.targets]
        if target and target.rpartition(".")[2] in SQUARE_ROOT_PROPERTIES:
            p["x-msdial-scale"] = "cosine (stored squared)"
        elif target and target.rpartition(".")[2] in SQUARE_ROOT_PROPERTIES.values():
            p["x-msdial-scale"] = "squared cosine"
        if dump_entry and len(arm.targets) == 1:
            p["x-msdial-clr-type"] = clr_name(dump_entry["clr_type"]) + ("?" if dump_entry.get("nullable") else "")
        p["x-msdial-in-template"] = canonical in tmpl
        p["x-msdial-reader"] = arm.function
        p["x-msdial-source"] = cp.cite(arm.label_offsets[arm.labels.index(canonical)])
        if arm.kind == "lipid-class-list":
            by_mode = OrderedDict()
            for q in dump["lbm_queries_public"]:
                by_mode.setdefault(q["ion_mode"], []).append(f"{q['lbm_class']} {q['adduct']}")
            p["x-msdial-lbm-queries"] = by_mode
            p["x-msdial-lbm-class-names"] = dump["lbm_class_names"]
        properties[canonical] = p
        for alias in arm.labels:
            if alias == canonical:
                continue
            properties[alias] = OrderedDict([
                ("$ref", json_pointer(canonical)),
                ("deprecated", True),
                ("x-msdial-alias-of", canonical),
                ("x-msdial-source", cp.cite(arm.label_offsets[arm.labels.index(alias)])),
            ])
    if mismatches:
        raise SystemExit("generate_schema: template and parameter object disagree: " + "; ".join(f"{k}: template {a!r} vs object {b!r}" for k, a, b in mismatches))

    lp = sources["LcmsProcess"]
    ap, ai = sources["AdductIonParser"], sources["AdductIon"]
    refusals = [
        {"id": "reader-exception",
         "rule": "An adduct that passes the release's adduct format check but cannot be converted stops the reader on its line: in 'Searched adduct ions', or in an entry of 'Searched lipid class' whose class is an LbmClass name, a charge or multimer count of 2147483648 or more ('Value was either too large or too small for an Int32.'), or one written in decimal digits other than 0-9, which the format check's \\d accepts (for example Arabic-Indic digits in a file with a byte-order mark: 'Input string was not in a correct format.' on net48, \"The input string '<digits>' was not in a correct format.\" on net8); on the Windows net48 build also a multiplier inside the brackets too large for a Double ('Value was either too large or too small for a Double.'). The Console prints the exception, writes no key record and exits with status 1.",
         "source": ap.find_line('return int.Parse(match.Groups["charge"].Value);'),
         "checked_at": ai.find_line("var chargeNum = AdductIonParser.GetChargeNumber(adductName);")},
        {"id": "blank-filtering-conflict", "rule": "Both shorthand keys ('Sample max / blank average' and 'Sample average / blank average') applied, or a shorthand key applied together with a different applied 'Blank filtering' or a different applied 'Fold change for blank filtering' (compared as float). Raised after the key record is written, with the message \"Method file '<file name>': \" followed by the conflict.",
         "source": cp.find_line("private static string? BlankFilteringConflict")},
        {"id": "illegal-path-characters", "runtime": "net48",
         "rule": "Windows net48 build only. The reader resolves each non-blank library path (MSP, LBM, Text DB, Isotope text DB, the two compound libraries, RT correction peak selection file, automatic RT correction anchor library) after the key record is written: it expands environment variables, which on .NET Framework ends the path at its first NUL character, and calls Path.GetFullPath. A path holding a character .NET Framework refuses in a path (any of the five characters <, >, |, * and ?, a double quote, or a control character such as a tab) stops the run with 'Illegal characters in path.', a colon after the drive letter with 'The given path's format is not supported.', and a path that is empty before its first NUL with 'The path is not of a legal form.'. The reader stops at the first such path. A non-ASCII character in a file without a byte-order mark is read as '?', so a path with non-ASCII characters is refused too. The net8 build accepts these characters (and then finds no file). A NUL character inside a path is expected to stop the Linux build ('Null character in path.'); that is inferred from the .NET runtime, not observed with this release.",
         "source": cp.find_line("private static string ResolvePathFromMethodFile("),
         "checked_at": cp.cite(cp.text.index("ResolveFilePaths(param, filepath);", cp.text.index("public static MsdialLcmsParameter ReadForLcmsParameter(")))},
        {"id": "two-rt-corrections", "rule": "'Execute automatic RT correction for alignment' and 'Execute RT correction' both True.", "source": lp.find_line("User-defined RT correction and automatic alignment RT correction cannot be enabled together")},
        {"id": "automatic-rt-correction-needs-alignment", "rule": "'Execute automatic RT correction for alignment' True and 'Together with alignment' False.", "source": lp.find_line("Automatic alignment RT correction requires Together with alignment: True.")},
        {"id": "preview-only-unusable", "rule": "Any non-blank 'Automatic RT correction preview only' line that is neither True nor False.", "source": lp.find_line("is neither True nor False; the run is refused rather than run in full.")},
        {"id": "preview-only-needs-execute", "rule": "'Automatic RT correction preview only' True while 'Execute automatic RT correction for alignment' is False.", "source": lp.find_line("Automatic RT correction preview only requires Execute automatic RT correction for alignment: True.")},
        {"id": "automatic-rt-correction-settings", "rule": "When automatic RT correction is executed: MS1 tolerance for alignment > 0, RT bin width > 0, match RT tolerance > 0, minimum anchors >= 2, maximum anchors >= minimum anchors, intensity quantile, maximum peak width quantile, minimum sample coverage, reference centrality weight and anchor peak selection RT weight in [0, 1], local support RT window >= 0 (NaN fails every check). The checks run in this order and the first failure is the only one reported, as an ArgumentOutOfRangeException: 'Automatic alignment RT correction settings cannot be used: ' and the check's text, then \" (Parameter '<name>')\" on net8 or a line 'Parameter name: <name>' on net48, and a line 'Actual value was <value>.'.",
         "source": sources["AutoRt"].find_line("public static void ValidateParameter(AutomaticAlignmentRetentionTimeCorrectionParameter parameter, double mzTolerance)"), "checked_at": lp.find_line("Automatic alignment RT correction settings cannot be used")},
        {"id": "anchor-library-required", "rule": "Automatic RT correction executed with anchor mode UserOnly or Hybrid and a blank 'Automatic RT correction anchor library file path' (a path to a missing or malformed file is refused too, which needs the file to check).",
         "source": sources["AnchorLibrary"].find_line("Automatic RT correction anchor library file path is required when the anchor mode is UserOnly or Hybrid.")},
        {"id": "rt-correction-library-required", "rule": "'Execute RT correction' True and a blank 'Compounds library file path for RT correction' (a missing file, or one with no enabled standard, is refused too, which needs the file to check).",
         "source": sources["RtCorrection"].find_line("Compounds library file path for RT correction is required when Execute RT correction is True.")},
        {"id": "annotator-settings-path-characters", "runtime": "net48",
         "rule": "Windows net48 build only: 'MSP annotator settings file path' or 'Text annotator settings file path' holding a double quote, <, >, | or a control character (NUL included) stops the run with 'Illegal characters in path.': these two paths are not resolved like the library paths but passed as read to Path.IsPathRooted, which refuses those characters (*, ? and ':' pass, and the table is then not found). The MSP table is read after the RT correction library check, before the analysis files are read; the Text table after the analysis files are listed, before any data are processed. A preview ('Automatic RT correction preview only: True') reads neither.",
         "source": cp.find_line("public static List<MspAnnotatorSetting> ReadMspAnnotatorSettings(string filepath, ParameterBase param) {"),
         "checked_at": [lp.find_line("mspAnnotatorSettings = ConfigParser.ReadMspAnnotatorSettings(methodFile, param);"),
                        lp.find_line("var textAnnotatorSettings = ConfigParser.ReadTextAnnotatorSettings(methodFile, param);")]},
    ]

    schema = OrderedDict()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"https://raw.githubusercontent.com/systemsomicslab/docker-MSDIAL.console/main/schema/msdial-console-method-lcms-{release['version']}.schema.json"
    schema["title"] = f"MS-DIAL Console {release['version']} LC-MS method file"
    schema["$comment"] = (
        f"Generated by tools/generate_schema.py from systemsomicslab/MsdialWorkbench tag {release['tag']} "
        f"(commit {release['commit']}): {CONFIG_PARSER} (keys, aliases, value parsers, enum subsets, ranges, source lines), "
        f"the template that release writes (MSDIALCUI template lcms, tests/methods/template-lcms.txt) and a reflection dump of the "
        f"release's parameter defaults (schema/sources/release-dump-lcms-{release['version']}.json, build {dump.get('build_display_version')} "
        f"commit {dump.get('build_commit')}). Do not edit by hand; see GENERATED.md. JSON Schema cannot express the method file's "
        f"cross-key and order rules (the run refusals in x-msdial-refusals, 'Searched lipid class' reading Ion mode, Is private version "
        f"and Solvent type at its own line, and different spellings of one setting where the last line wins); tools/validate_method.py applies them."
    )
    schema["description"] = (
        f"The key/value map an LC-MS method file of MS-DIAL Console {release['version']} parses to (MSDIALCUI lcms -m FILE). "
        "Instance keys are the method-file keys lower-cased (the Console matches keys case-insensitively); instance values are the "
        "values converted as x-msdial-parser says (numbers, integers, booleans; enum names in their canonical spelling; everything else "
        "as text). Only keys the release's LC-MS reader recognises are properties. The Console ignores any other key (it reports it as "
        "unrecognised, NO EFFECT, and runs on), so this schema rejects it. Aliases are marked deprecated and refer to their canonical key."
    )
    schema["type"] = "object"
    schema["propertyNames"] = {"pattern": "^[^A-Z]*$", "$comment": "Keys are matched case-insensitively; the instance carries them lower-cased."}
    schema["additionalProperties"] = False
    schema["x-msdial-release"] = OrderedDict([
        ("version", release["version"]), ("tag", release["tag"]), ("commit", release["commit"]),
        ("console_command", "lcms"), ("docker_image", f"ghcr.io/systemsomicslab/msdial-console:{release['version']}-r1"),
        ("reader", f"{CONFIG_PARSER} ReadForLcmsParameter ({meta['chain']})"),
        ("reader_chain", ["ReadCommonParameter", "ExcludedMassListLine"] + meta["side_lines"]),
    ])
    schema["x-msdial-method-file"] = OrderedDict([
        ("encoding", "Read as ASCII with byte-order-mark detection: a UTF-8, UTF-16 or UTF-32 BOM switches to that encoding; without one, every non-ASCII byte becomes '?'."),
        ("lines", "Split at CR, LF or CRLF. A line is skipped when it is empty, shorter than 2 characters, starts with '#' after leading white space, or has neither ':' nor '='."),
        ("separator", "The first ':' or '=' on the line, whichever comes first; the value may contain further ':' or '=' (for example a Windows path)."),
        ("comments", "Only whole lines starting with '#'. Text after a value is part of the value."),
        ("trimming", "Key and value are trimmed; then one pair of matching surrounding quotes (\" or ') is removed from the value and it is trimmed again."),
        ("key_matching", "Case-insensitive: the readers switch on the key lower-cased with string.ToLower() of the current culture, a simple per-character case mapping (in a non-Turkish culture a capital I with dot above, U+0130, becomes 'i'); internal spacing and punctuation must match exactly. The key record counts repeats with OrdinalIgnoreCase (simple upper-casing), so two spellings that differ by such a character select the same key without being reported as repeated."),
        ("blank_values", "A key with an empty value is recorded as blank and keeps its default."),
        ("repeated_keys", "last-applied-line-wins: every line is read in order; a blank or unusable later line leaves the earlier value in place. Repeats are counted per spelling, ignoring case, so two different spellings of one setting are not reported as repeated."),
        ("unrecognised_keys", "Recorded as unrecognised and printed as NO EFFECT; never fatal."),
        ("unusable_values", "A recognised key whose value cannot be read is recorded as unusable and keeps its default; never fatal by itself."),
        ("numbers", "double.TryParse with NumberStyles.Float and the invariant culture: optional sign, '.' as decimal separator, optional exponent, no thousands separators. The net8 build (Linux, the Docker image) also reads NaN and Infinity in any letter case, and reads an overflow such as 1e400 as Infinity; the Windows net48 build records those values as unusable. Both builds accept NUL characters after a number (after any trailing white space), as .NET number parsing does; NaN and Infinity followed by a NUL are unusable. The numeric types of this schema exclude non-finite values."),
        ("relative_paths", "Library paths are resolved against the method file's folder; the working directory is used only when the file is not in the method file's folder but is in the working directory (the Console then says so). Environment variables are expanded. The annotator settings tables are read relative to the method file's folder only. On the Linux image a Windows path such as C:\\x is not rooted and is read as a relative path."),
        ("key_record", "<method stem>.keys.json beside the method file, schema msdial-method-file-keys.v1, with applied, unrecognised, unusable ('key: value'), blank and repeated ({key, lines, used})."),
    ])
    schema["x-msdial-refusals"] = refusals
    schema["properties"] = properties
    return schema


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--msdial-repo", type=Path, required=True, help="MsdialWorkbench git checkout (only read with git show)")
    ap.add_argument("--ref", default="MSDIAL-v5.5.261105", help="release tag (default %(default)s)")
    ap.add_argument("--version", dest="release_version", default="5.5.261105")
    ap.add_argument("--template", type=Path, default=Path("tests/methods/template-lcms.txt"))
    ap.add_argument("--dump", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--print-targets", action="store_true", help="print the property paths tools/dump_release_parameters.ps1 must read")
    ap.add_argument("--print-arms", action="store_true", help="print the classified reader arms (debugging)")
    args = ap.parse_args(argv)

    commit = git_commit(args.msdial_repo, args.ref)
    sources = {
        "ConfigParser": Source(CONFIG_PARSER, git_show(args.msdial_repo, commit, CONFIG_PARSER)),
        "LcmsProcess": Source(LCMS_PROCESS, git_show(args.msdial_repo, commit, LCMS_PROCESS)),
        "MethodFileTemplate": Source(TEMPLATE_SOURCE, git_show(args.msdial_repo, commit, TEMPLATE_SOURCE)),
        "AutoRt": Source(AUTO_RT_SOURCE, git_show(args.msdial_repo, commit, AUTO_RT_SOURCE)),
        "AnchorLibrary": Source(ANCHOR_LIBRARY_SOURCE, git_show(args.msdial_repo, commit, ANCHOR_LIBRARY_SOURCE)),
        "RtCorrection": Source(RT_CORRECTION_SOURCE, git_show(args.msdial_repo, commit, RT_CORRECTION_SOURCE)),
        "SearchParameter": Source(SEARCH_PARAMETER_SOURCE, git_show(args.msdial_repo, commit, SEARCH_PARAMETER_SOURCE)),
        "AdductIonParser": Source(ADDUCT_PARSER_SOURCE, git_show(args.msdial_repo, commit, ADDUCT_PARSER_SOURCE)),
        "AdductIon": Source(ADDUCT_ION_SOURCE, git_show(args.msdial_repo, commit, ADDUCT_ION_SOURCE)),
        "PeakAligner": Source(PEAK_ALIGNER_SOURCE, git_show(args.msdial_repo, commit, PEAK_ALIGNER_SOURCE)),
        "IsotopeTracking": Source(ISOTOPE_TRACKING_SOURCE, git_show(args.msdial_repo, commit, ISOTOPE_TRACKING_SOURCE)),
        "ParameterBase": Source(PARAMETER_BASE_SOURCE, git_show(args.msdial_repo, commit, PARAMETER_BASE_SOURCE)),
        "LightRunner": Source(LIGHT_RUNNER_SOURCE, git_show(args.msdial_repo, commit, LIGHT_RUNNER_SOURCE)),
    }
    for computed, storage in SQUARE_ROOT_PROPERTIES.items():
        sources["SearchParameter"].find_line(f"get => (float)System.Math.Sqrt({storage});")
        sources["SearchParameter"].find_line(f"public float {computed} {{")
    arms, meta = extract_lcms_reader(sources["ConfigParser"])

    if args.print_arms:
        for arm in arms:
            print(json.dumps({"labels": arm.labels, "kind": arm.kind, "targets": arm.targets, "enum": arm.enum_type,
                              "literals": arm.literals, "cs": arm.case_sensitive_literals, "min": arm.minimum, "max": arm.maximum,
                              "reader": arm.function, "source": sources["ConfigParser"].cite(arm.label_offsets[0])}))
        return 0
    if args.print_targets:
        targets = []
        for arm in arms:
            for t in arm.targets:
                if not t.startswith("Console.") and t != "LipidQueryContainer" and t not in targets:
                    targets.append(t)
                    if t.rpartition(".")[2] in SQUARE_ROOT_PROPERTIES and storage_of(t) not in targets:
                        targets.append(storage_of(t))
        print(json.dumps(targets, indent=1))
        return 0
    if not args.dump or not args.out:
        ap.error("--dump and --out are required to write the schema")
    dump = json.loads(args.dump.read_text(encoding="utf-8-sig"))
    if dump.get("build_commit") and dump["build_commit"] != commit:
        raise SystemExit(f"generate_schema: the dump is of commit {dump['build_commit']}, the source of {commit}")
    template_text = args.template.read_text(encoding="utf-8")
    release = {"version": args.release_version, "tag": args.ref, "commit": commit}
    schema = build_schema(arms, meta, template_text, dump, sources, release)
    args.out.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    canonical = sum(1 for p in schema["properties"].values() if "$ref" not in p)
    aliases = len(schema["properties"]) - canonical
    print(f"wrote {args.out}: {canonical} keys, {aliases} aliases, {len(schema['properties'])} accepted spellings", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
