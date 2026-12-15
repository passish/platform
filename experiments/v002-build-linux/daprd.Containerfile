# EXPERIMENTAL local image for the patched daprd. No base image, no package
# manager: only the binary and the Dapr Apache-2.0 license text.
FROM scratch
COPY LICENSE /licenses/dapr/LICENSE
COPY daprd /daprd
USER 65532:65532
ENTRYPOINT ["/daprd"]
