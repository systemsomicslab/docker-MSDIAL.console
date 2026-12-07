# syntax=docker/dockerfile:1
FROM --platform=$BUILDPLATFORM alpine:3.23 AS unpack

# The release bundles its own .NET 8 runtime for Linux x86-64.
ARG TARGETARCH
RUN test "$TARGETARCH" = amd64 || { echo 'Build MS-DIAL with --platform=linux/amd64' >&2; exit 1; }

ADD --checksum=sha256:ff677bf9ff5d2193f46422b0edaaa7ed00a68c139adc9d94fdbaaf0c44e4b011 \
    https://github.com/systemsomicslab/MsdialWorkbench/releases/download/MSDIAL-v5.5.261105/MSDIAL.console.v5.5.261105-linux-net8.zip /tmp/msdial.zip
RUN unzip -q /tmp/msdial.zip -d /msdial \
    && chmod 0755 /msdial/MSDIALCUI /msdial/createdump

FROM mcr.microsoft.com/dotnet/runtime-deps:8.0-bookworm-slim
COPY --from=unpack /msdial/ /opt/msdial/
WORKDIR /data
ENTRYPOINT ["/opt/msdial/MSDIALCUI"]
CMD ["--help"]
