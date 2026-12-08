# docker-MSDIAL.console

Run MS-DIAL Console 5.5.261105 in Docker to process LC-MS data and export mzTab-M results.

The Dockerfile uses the vendor-unsupported Linux build. **This build supports only mzML (`.mzML`) files as raw data input.** Convert instrument-native raw files to mzML before processing. [Download the vendor-unsupported MS-DIAL Console archive](https://github.com/systemsomicslab/MsdialWorkbench/releases/download/MSDIAL-v5.5.261105/MSDIAL.console.v5.5.261105-linux-net8-vendor-unsupported.zip)

## Pull the published image

Pull the public Linux x86-64 image from any directory. The LC-MS examples below use this image directly. [GitHub Container Registry package](https://github.com/orgs/systemsomicslab/packages/container/package/msdial-console)

```sh
docker pull --platform linux/amd64 ghcr.io/systemsomicslab/msdial-console:5.5.261105
```

Galaxy Docker jobs use `ghcr.io/systemsomicslab/msdial-console:5.5.261105-galaxy.1`. This image lets Galaxy start its job shell and call the console at `/opt/msdial/MSDIALCUI`.

## Run the console

Run the image to display the available MS-DIAL commands.

```sh
docker run --rm --platform linux/amd64 ghcr.io/systemsomicslab/msdial-console:5.5.261105
```

### Check the console version

The image tag `5.5.261105` identifies the upstream MS-DIAL release. The maintainers rebuilt the vendor-unsupported console from that same release commit (`b0305d327`) on December 8, 2026. The console uses its build date (`YYMMDD`) as the last part of its version, so `--version` reports `5.5.261208`. [Upstream release notes for builds without vendor libraries](https://github.com/systemsomicslab/MsdialWorkbench/releases/tag/MSDIAL-v5.5.261105)

```sh
docker run --rm --platform linux/amd64 ghcr.io/systemsomicslab/msdial-console:5.5.261105 --version
```

## Generate an LC-MS method template

Run this command from the directory where you want to save `method.txt`. It mounts the current directory at `/data`, the console's working directory.

```sh
docker run --rm --platform linux/amd64 -v "$PWD:/data" \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105 template lcms -o method.txt
```

## Export aligned LC-MS results as mzTab-M

Start in the directory containing the generated `method.txt`. Copy your `.mzML` files into a writable `input/` subdirectory, where MS-DIAL also writes its intermediate files.

With the generated method, MS-DIAL aligns the samples by default and automatically exports the result as mzTab-M. If you have disabled alignment, set `Together with alignment: True` in `method.txt`.

```sh
mkdir -p results
docker run --rm --platform linux/amd64 -v "$PWD:/data" \
  ghcr.io/systemsomicslab/msdial-console:5.5.261105 lcms \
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
  ghcr.io/systemsomicslab/msdial-console:5.5.261105 lcms \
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

## Build the image

For an optional local build, run this command from the repository root. You can substitute the local tag `msdial-console:5.5.261105` in the `docker run` commands above.

```sh
docker build --platform linux/amd64 -t msdial-console:5.5.261105 .
```

## Publish to GitHub Container Registry

Push a version tag to build the tagged commit for `linux/amd64`. For example, `v5.5.261105` and `5.5.261105` both publish `ghcr.io/systemsomicslab/msdial-console:5.5.261105`. Prerelease suffixes such as `-rc.1` carry through to the image tag. The workflow signs in with the repository's `GITHUB_TOKEN`.

```sh
git tag v5.5.261105
git push origin refs/tags/v5.5.261105
```

To package a newer MS-DIAL release, update the download URL and SHA-256 checksum in the Dockerfile before tagging that commit.

Tags ending in `-galaxy.N` build `Dockerfile.galaxy`, which pins the published console image by digest. For a new MS-DIAL release, publish its console image first, then update the base tag and digest in `Dockerfile.galaxy` before creating the Galaxy tag.

### Publish manually

From the repository root, sign in with a GitHub account that can publish packages to `systemsomicslab`. Replace `YOUR_GITHUB_USERNAME` with your username and enter a personal access token (classic) with `write:packages` at the password prompt.

```sh
docker login ghcr.io -u YOUR_GITHUB_USERNAME
docker buildx build --platform linux/amd64 \
  --label org.opencontainers.image.source=https://github.com/systemsomicslab/docker-MSDIAL.console \
  --tag ghcr.io/systemsomicslab/msdial-console:5.5.261105 --push .
```

The source label links the package to this repository. For a new package, select **Public** in its GitHub package settings to allow anonymous pulls. [GitHub Container Registry guide](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
