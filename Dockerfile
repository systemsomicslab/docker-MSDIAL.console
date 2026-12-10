# syntax=docker/dockerfile:1
FROM --platform=$BUILDPLATFORM alpine:3.23 AS unpack

# The release bundles its own .NET 8 runtime for Linux x86-64.
ARG TARGETARCH
RUN test "$TARGETARCH" = amd64 || { echo 'Build MS-DIAL with --platform=linux/amd64' >&2; exit 1; }

ADD --checksum=sha256:84ce35b6be2797ed26e4965aa3122d1afb8de74652492ea2f94602419edda049 \
    https://github.com/systemsomicslab/MsdialWorkbench/releases/download/MSDIAL-v5.5.261105/MSDIAL.console.v5.5.261105-linux-net8-vendor-unsupported.zip /tmp/msdial.zip
RUN unzip -q /tmp/msdial.zip -d /msdial \
    && chmod 0755 /msdial/MSDIALCUI /msdial/createdump

FROM mcr.microsoft.com/dotnet/runtime-deps:8.0-bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pandas \
    && rm -rf /var/lib/apt/lists/*
COPY --from=unpack /msdial/ /opt/msdial/
WORKDIR /data
