# How the method-file schema is generated

`schema/msdial-console-method-lcms-5.5.261105.schema.json` is generated. Do not edit it by hand: change
`tools/generate_schema.py` and regenerate. It describes the LC-MS method file (`MSDIALCUI lcms -m FILE`) of
exactly one release, MS-DIAL Console 5.5.261105 (MsdialWorkbench tag `MSDIAL-v5.5.261105`, commit
`b0305d327c9b77816496c8bcc2bfdb7f259f6b97`), the release this image packages.

## Inputs

All three inputs come from the same release.

| Input | What it supplies | Kept in this repository as |
| --- | --- | --- |
| `tests/MSDIAL5/MsdialCoreTestApp/Parser/ConfigParser.cs` at the tag, read with `git show` | every key and alias, the value parser of each key, the accepted enum names (including the older keys that accept only a subset), ranges, what happens to a value the reader cannot use, and the source line of each | nothing; the generator reads the tag |
| `LcmsProcess.cs`, `AutomaticAlignmentRetentionTimeCorrection.cs`, `AutomaticRtCorrectionUserAnchors.cs`, `RetentionTimeCorrectionProcess.cs`, `MethodFileTemplate.cs`, `MsRefSearchParameterBase.cs`, `AdductIonParser.cs`, `AdductIon.cs`, `PeakAligner.cs`, `IsotopeTracking.cs`, `ParameterBase.cs`, `LcmsAlignmentLightRunner.cs` at the tag | the start-up refusals and their source lines, the keys that are read but used by no process, the square-root (cosine-scale) keys, what the alignment does with the isotope tracking keys and the isotope dictionary they index | nothing; the generator reads the tag |
| The template the release writes, `MSDIALCUI template lcms` | the display spelling and the default of the 108 keys it writes (8 of them left blank) | `tests/methods/template-lcms.txt` |
| A reflection dump of the release's `MsdialLcmsParameter` | the default of every key the template leaves out, the CLR type behind each key, the member names and values of every enum, and the 364 public LBM queries `Searched lipid class` selects from | `schema/sources/release-dump-lcms-5.5.261105.json` |

The generator stops instead of guessing when:

* a `case` arm of the LC-MS reader chain matches none of its value-parser patterns (a new kind of key needs the
  generator extended);
* the reader chain, a refusal message or a cited source line is no longer where it expects it;
* the template and the parameter object disagree on a default, apart from the two disagreements the template
  generator documents (`Acquisition type`, which the template writes as `DDA` while the object holds `None`, which
  the run turns into DDA, and `Searched adduct ions`, which the template writes as `[M+H]+` while the object
  starts empty and peak character estimation falls back to [M+H]+ or [M-H]-);
* the dump is of another commit than the tag.

## Regenerating for 5.5.261105

You need Python 3.8 or later, git, and a MsdialWorkbench clone that has the tag. The generator only runs
`git show`; it does not check anything out.

```sh
python3 tools/generate_schema.py --msdial-repo path/to/MsdialWorkbench \
  --dump schema/sources/release-dump-lcms-5.5.261105.json \
  --out schema/msdial-console-method-lcms-5.5.261105.schema.json
python3 tests/run_tests.py --msdial-repo path/to/MsdialWorkbench
```

`run_tests.py --msdial-repo` regenerates the schema into a temporary file and fails unless it is byte for byte
the committed one.

## Regenerating for the next release

1. Unpack the release's Console assets (the Windows `windows-net48` zip for the dump below, and the asset this
   image packages for the template and the recorded behaviour).
2. Write the template with that release and keep it as the template input:
   `MSDIALCUI template lcms -o tests/methods/template-lcms.txt`.
3. Write the list of parameter paths the reader assigns, then dump them from the release's own assemblies
   (Windows PowerShell 5.1 with the net48 asset; this is the tested route):

   ```powershell
   python tools/generate_schema.py --msdial-repo path\to\MsdialWorkbench --ref MSDIAL-vX.Y.Z --print-targets > targets.json
   powershell -NoProfile -ExecutionPolicy Bypass -File tools\dump_release_parameters.ps1 `
       -Release path\to\unzipped-windows-net48-asset -Targets targets.json `
       -Out schema\sources\release-dump-lcms-X.Y.Z.json
   ```

4. Generate the schema under a new name, `schema/msdial-console-method-lcms-X.Y.Z.schema.json`, with
   `--ref MSDIAL-vX.Y.Z --version X.Y.Z`. Keep the old schema: a method file belongs to the release that reads it.
5. Record what the new Console does with every test method file, for the build the image ships and for the
   Windows build:

   ```sh
   python3 tools/record_console_truth.py --console path/to/MSDIALCUI --label "<asset name and sha256>"
   python3 tools/record_console_truth.py --console path/to/MSDIALCUI.exe --label "<asset name and sha256>" \
     --out tests/expected/net48
   ```

   On a machine without Linux, the managed assemblies of the Linux asset run with `dotnet MSDIALCUI.dll` once
   the bundled runtime files are removed and a framework-dependent `MSDIALCUI.runtimeconfig.json` is written;
   that is how the net8 results in `tests/expected/` were recorded.
6. Point `tools/validate_method.py` and `tests/run_tests.py` at the new schema, update the release-specific rules
   in `validate_method.py` (the storage names in `S`, the refusals and their order, which follow
   `LcmsProcess.Run`), run `python3 tests/run_tests.py --msdial-repo ...`, review every changed line of
   `tests/expected/*.expect.json` (`--write-expectations` rewrites them) and commit.

A release that ships a native method-file check in the Console (`MSDIALCUI validate`, in preparation in
MsdialWorkbench) should be checked with that command instead; this schema and script then document only
5.5.261105.

## What was verified for 5.5.261105, and how

* The release assets used are the published ones: the sha256 of the Linux, Windows and macOS zips matched the
  GitHub release assets, and the Linux zip is the one the Dockerfile pins
  (`84ce35b6be2797ed26e4965aa3122d1afb8de74652492ea2f94602419edda049`). `MSDIALCUI --version` prints
  `5.5.261208` and commit `b0305d327c9b77816496c8bcc2bfdb7f259f6b97`.
* `template lcms` from the Linux (net8) and the Windows (net48) build are identical.
* The 200 accepted spellings (180 keys and 20 aliases) agree with an inventory made independently from the same
  tag by reading the source by hand.
* For each of the 22 files in `tests/methods/`, the Console of both builds was run with an empty input folder
  (`MSDIALCUI lcms -i empty -o out -m FILE`). A file that passes every method-file check reaches
  "Loading analysis files.." and stops at "No input file existed."; a refused file stops earlier with its own
  message. The key record it wrote (`FILE.keys.json`) and the refusal are in `tests/expected/*.console.json`
  (net8) and `tests/expected/net48/*.console.json`. `tests/run_tests.py` requires `validate_method.py` to
  reproduce every key record exactly (or to know that the Console wrote none), to refuse exactly the files the
  Console refused, and to give, as the `console_message` of its first refusal, exactly the line the Console
  printed (the Windows console prints a character outside ASCII as `?`).
* The net8 results were recorded with the Linux asset's managed assemblies on the .NET 8 runtime of a Windows
  machine, not inside the Linux container. Parsing is the same code; behaviour that depends on the operating
  system's path rules (a Windows path read on Linux) was not recorded and is stated as an inference.
* A NUL character inside a library path was observed on both Windows builds (the path ends at the NUL, and a
  path with nothing before it stops the run). That the Linux build stops with "Null character in path." is
  inferred from the .NET runtime and not observed; the validator warns about it rather than refusing.
* The key folding (a capital I with dot above, U+0130, read as `i`) was observed on a machine with a
  non-Turkish culture. Under a Turkish culture `string.ToLower()` maps letters differently; that was not
  tested.
* What isotope tracking does in a run (`x-msdial-effect` of the five isotope tracking keys) is read from the
  source at the tag, not observed: no run with data and `Tracking isotope label: True` was made. The release's
  template calls the feature unsupported from the Console; the schema keeps that statement as
  `template_statement` and does not mark the keys as without effect.
