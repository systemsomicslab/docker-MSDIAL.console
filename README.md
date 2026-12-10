# docker-MSDIAL.console

Run MS-DIAL Console 5.5.261105 in Docker to process LC-MS data and export mzTab-M results.

The Dockerfile uses the vendor-unsupported Linux build. **This build supports only mzML (`.mzML`) files as raw data input.** Convert instrument-native raw files to mzML before processing. [Download the vendor-unsupported MS-DIAL Console archive](https://github.com/systemsomicslab/MsdialWorkbench/releases/download/MSDIAL-v5.5.261105/MSDIAL.console.v5.5.261105-linux-net8-vendor-unsupported.zip)

## Pull the published image

Pull the public Linux x86-64 image from any directory. The LC-MS examples below use this image directly. [GitHub Container Registry package](https://github.com/orgs/systemsomicslab/packages/container/package/msdial-console)

```sh
docker pull --platform linux/amd64 ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1
```

## Run the console

Run the image to display the available MS-DIAL commands.

```sh
docker run --rm --platform linux/amd64 \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 /opt/msdial/MSDIALCUI --help
```

### Check the console version

Image tag `5.5.261105-r1` packages upstream MS-DIAL release `5.5.261105`. The maintainers rebuilt the vendor-unsupported console from that same release commit (`b0305d327`) on December 8, 2026. The console uses its build date (`YYMMDD`) as the last part of its version, so `--version` reports `5.5.261208`. [Upstream release notes for builds without vendor libraries](https://github.com/systemsomicslab/MsdialWorkbench/releases/tag/MSDIAL-v5.5.261105)

```sh
docker run --rm --platform linux/amd64 \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 /opt/msdial/MSDIALCUI --version
```

## Generate an LC-MS method template

Run this command from the directory where you want to save `method.txt`. It mounts the current directory at `/data`, the console's working directory.

```sh
docker run --rm --platform linux/amd64 -v "$PWD:/data" \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 /opt/msdial/MSDIALCUI template lcms -o method.txt
```

## Export aligned LC-MS results as mzTab-M

Start in the directory containing the generated `method.txt`. Copy your `.mzML` files into a writable `input/` subdirectory, where MS-DIAL also writes its intermediate files.

With the generated method, MS-DIAL aligns the samples by default and automatically exports the result as mzTab-M. If you have disabled alignment, set `Together with alignment: True` in `method.txt`.

```sh
mkdir -p results
docker run --rm --platform linux/amd64 -v "$PWD:/data" \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 /opt/msdial/MSDIALCUI lcms \
  --input /data/input --method /data/method.txt --output /data/results
```

The host file `./results/AlignResult-<timestamp>.mzTab` contains the aligned features and their peak heights across samples. Display the filename and confirm that it declares mzTab-M version `2.0.0-M` with

```sh
grep -H 'mzTab-version' ./results/AlignResult-*.mzTab
```

See the [MS-DIAL tutorial on mzTab-M output](https://systemsomicslab.github.io/msdial5tutorial/consoleapp.html#mztab-m-output) for descriptions of the metadata, features, and identification evidence in the file.

## Generate an mzTab-M identification evidence table

This example matches an acquired MS/MS spectrum from Michael Witting's positive-ion DDA pesticide mix to Eawag's cyproconazole reference spectrum. MS-DIAL links the aligned feature to a small molecule evidence row (`SME`) containing the library match and the source scan. [Pesticide mix mzML dataset](https://doi.org/10.5281/zenodo.20729093) · [MassBank reference MSBNK-Eawag-EQ00008602](https://github.com/MassBank/MassBank-data/blob/2026.11/Eawag/MSBNK-Eawag-EQ00008602.txt)

Create a fresh example directory. Download the 40 MB DDA run and request the reference in MS-DIAL's MSP format.

```sh
mkdir -p evidence-demo/input evidence-demo/results
cd evidence-demo
curl -fL 'https://zenodo.org/records/20729093/files/PestMix1_DDA.mzML?download=1' \
  -o input/PestMix1_DDA.mzML
curl -fL https://massbank.eu/MassBank-export/convert \
  -H 'Content-Type: application/json' \
  --data '{"format":"riken_msp","record_list":["MSBNK-Eawag-EQ00008602"]}' \
  -o cyproconazole.msp
```

Point the method at the reference library and enable alignment. The other processing and spectral matching settings use the MS-DIAL defaults.

```sh
cat > method.txt <<'EOF'
MS1 data type: Centroid
MS2 data type: Centroid
Ion mode: Positive
Target omics: Metabolomics
MSP file path: cyproconazole.msp
Together with alignment: True
EOF

docker run --rm --platform linux/amd64 -v "$PWD:/data" \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 /opt/msdial/MSDIALCUI lcms \
  --input /data/input --method /data/method.txt --output /data/results
```

Print the evidence row with its filename and line number. In the tested run, it contained `MspDB:Cyproconazole` and `ms_run[1]:ms1scanID=3391 ms2scanID=3373`.

```sh
grep -nH '^SME[[:space:]]' ./results/AlignResult-*.mzTab
```

Stay in `evidence-demo/` and follow the validation steps below on this export. In the tested run, jmzTab-M 1.0.8 reported zero warnings or errors for both the structure and the controlled vocabulary checks.

## Validate the mzTab-M export with jmzTab-M

Use Java 24 or newer on the host. From the directory containing `results/`, download and unpack the command-line validator from the [jmzTab-M 1.0.8 release](https://github.com/lifs-tools/jmzTab-m/releases/tag/release-1.0.8).

```sh
curl -fLO https://github.com/lifs-tools/jmzTab-m/releases/download/release-1.0.8/jmztabm-cli-1.0.8-bin.zip
unzip -q jmztabm-cli-1.0.8-bin.zip
```

jmzTab-M 1.0.8 reports `assay does not support quantification modification!` on standard mzTab-M keys such as `assay[1]-custom[1]`. It accepts repeated `assay[1]-custom` keys and reads their values in order under the same assay. [mzTab-M specification, section 6.2.35](https://hupo-psi.github.io/mzTab/2_0-metabolomics-release/mzTab_format_specification_2_0-M_release.pdf#page=36)

Replace `<timestamp>` with the timestamp from the exported filename above. Write a validation copy in `validation/` with only the trailing custom-field indices removed. Keep the original indexed export in `results/` for exchange.

```sh
mztab='./results/AlignResult-<timestamp>.mzTab'
validation_file="./validation/${mztab##*/}"
mkdir -p ./validation

awk '
  BEGIN { FS = OFS = "\t" }
  $1 == "MTD" && $2 ~ /^assay\[[0-9]+\]-custom\[[0-9]+\]$/ {
    sub(/\[[0-9]+\]$/, "", $2)
  }
  { print }
' "$mztab" > "$validation_file"
```

Run the tutorial's checks on that copy. `-level Info` shows errors, warnings, and informational messages. [MS-DIAL validation tutorial](https://systemsomicslab.github.io/msdial5tutorial/consoleapp.html#validating-the-mztab-m-file)

```sh
validator=./jmztabm-cli/jmztabm-cli-1.0.8.jar

# Check the file structure.
java -jar "$validator" -c "$validation_file" -level Info

# Also check controlled vocabulary terms (uses internet access).
java -jar "$validator" -c "$validation_file" -level Info -s
```

Check the validation summaries as well as the exit status. `Warn-2056` reports `line -1` when a file contains summary and feature tables without an identification evidence table. The warning applies to the whole file. jmzTab-M 1.0.8 returns exit code 1 for warnings as well as errors.

## Check an LC-MS method file before a run

The Console runs with whatever it can read from a method file. A misspelt key, a value it cannot parse, or an older enum key given a value it does not take is reported on the console and in `method.keys.json`, but the run goes ahead with the default. Some combinations stop the run before any data are read. This repository describes the LC-MS method file of the packaged release and checks a file the way that release reads it, without running MS-DIAL.

- `schema/msdial-console-method-lcms-5.5.261105.schema.json` is a JSON Schema (draft 2020-12) of the key/value map an LC-MS method file of MS-DIAL Console 5.5.261105 parses to. It is generated from the release tag `MSDIAL-v5.5.261105` (commit `b0305d327`), the template that release writes, and the release's own parameter defaults. It lists the 180 keys the release's LC-MS reader recognises and 20 older spellings it still accepts (marked `deprecated`), each with its type, accepted values, range, default and source line. Keys are lower-cased in the schema, because the Console matches keys in any letter case. Line-format rules (first `:` or `=`, `#` comment lines, quotes, last line wins), the start-up refusals and the order-dependent keys are documented in its `x-msdial-*` annotations. JSON Schema cannot express them, so the schema alone does not check them. [How the schema is generated](GENERATED.md)
- `tools/validate_method.py` checks a method file the way the release reads it. It parses the file as the Console does, reports the same applied, unrecognised, unusable, blank and repeated keys as the Console's `method.keys.json`, and validates every value against the schema. It applies the start-up refusals the release decides from the method file alone, giving for the first one the line the Console prints, and warns about values that are recorded as applied but not used, dropped adduct and lipid-class entries, keys whose effect depends on their order (`Searched lipid class`), one setting written under two spellings, and isotope tracking, which the release runs although its template calls it unsupported. It needs Python 3.8 or newer and no other packages.

```sh
python3 tools/validate_method.py method.txt
```

| Exit status | Meaning |
| --- | --- |
| 0 | The file reads as written. |
| 1 | Warnings: the Console would run, but not exactly as the file reads (for example an unrecognised key or an unusable value). |
| 2 | The Console would refuse the file before processing any data, or the file cannot be read. |

`--json` prints the findings as JSON, `--keys-json` only the key record the Console would write, and `--instance` the parsed key/value map for any JSON Schema validator. `--check-paths` also checks that the files the method names exist: a relative library path is looked up beside the method file and then in the working directory, as the Console does, and the annotator settings tables beside the method file only. The default emulates the Linux (net8) build this image packages. `--runtime net48` emulates the Windows build of the same release, which differs in non-finite numbers such as `NaN`, in path characters it refuses, and in a NUL character inside a path.

For each of the 22 method files in `tests/methods/`, the test suite compares the script with what the release Console (both builds) wrote and decided, including the exact line it printed when it refused. Run it with `python3 tests/run_tests.py`.

### Use in a Galaxy tool

The image has no Python, so `validate_method.py` cannot run inside `msdial-console`. A Galaxy wrapper can run it as a separate step with a `python` requirement and pass the method file to the MS-DIAL step only when the exit status is 0 or 1. Exit status 1 can be shown to the user as warnings. Alternatively, the wrapper can read the `method.keys.json` the Console writes beside the method file after the run. That record lists the same five key lists, but only after the job has started.

The schema and the script describe release 5.5.261105 only. MsdialWorkbench is adding a native `MSDIALCUI validate` command in a separate pull request. Once a release ships it, use that command for that release and later ones instead of this script.

## Build the image

For an optional local build, run this command from the repository root. You can substitute the local tag `msdial-console:5.5.261105-r1` in the `docker run` commands above.

```sh
docker build --platform linux/amd64 -t msdial-console:5.5.261105-r1 .
```

## Publish to GitHub Container Registry

Push a version tag to build the tagged commit for `linux/amd64`. For example, `v5.5.261105-r1` and `5.5.261105-r1` both publish `ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1`. Prerelease suffixes such as `-rc.1` carry through to the image tag. The workflow signs in with the repository's `GITHUB_TOKEN`.

```sh
git tag v5.5.261105-r1
git push origin refs/tags/v5.5.261105-r1
```

To package a newer MS-DIAL release, update the download URL and SHA-256 checksum in the Dockerfile before tagging that commit.

### Publish manually

From the repository root, sign in with a GitHub account that can publish packages to `systemsomicslab`. Replace `YOUR_GITHUB_USERNAME` with your username and enter a personal access token (classic) with `write:packages` at the password prompt.

```sh
docker login ghcr.io -u YOUR_GITHUB_USERNAME
docker buildx build --platform linux/amd64 \
  --label org.opencontainers.image.source=https://github.com/systemsomicslab/docker-MSDIAL.console \
  --tag ghcr.io/systemsomicslab/msdial-console:5.5.261105-r1 --push .
```

The source label links the package to this repository. For a new package, select **Public** in its GitHub package settings to allow anonymous pulls. [GitHub Container Registry guide](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
