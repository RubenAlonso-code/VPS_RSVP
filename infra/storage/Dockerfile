# Initialisation tooling for Garage (F0-02).
#
# The dxflrs/garage image is a static image: no shell, no package manager, a single /garage binary.
# A one-shot bootstrap has to run several subcommands, so this image pairs that binary with a shell.
# The binary is statically linked, which is why alpine is enough (verified with `ldd`).

FROM dxflrs/garage:v1.0.1 AS garage

FROM alpine:3.20

# ca-certificates is required for TLS to the admin API; there is no other dependency.
RUN apk add --no-cache ca-certificates

COPY --from=garage /garage /usr/local/bin/garage
COPY garage-init.sh /usr/local/bin/garage-init.sh
RUN chmod 0755 /usr/local/bin/garage /usr/local/bin/garage-init.sh

ENTRYPOINT ["/bin/sh", "/usr/local/bin/garage-init.sh"]
