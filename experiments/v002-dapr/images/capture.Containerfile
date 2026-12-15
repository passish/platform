# Packet-capture helper used only to observe outbound attempts from isolated containers.
FROM docker.io/library/alpine@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
RUN apk add --no-cache tcpdump
