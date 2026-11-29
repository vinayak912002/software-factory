# syntax=docker/dockerfile:1
#
# Rust pack image (decision 0092): the builder image plus a Rust toolchain and an offline
# copy of the tldr pack's crates. factory.yaml `builder.image: factory-builder-rust`
# selects it for agent sessions and test runs; `staging.image` for staging steps. Build
# the builder image first, then:
#   docker build -t factory-builder-rust containers/builder-rust/
#
# - The toolchain (Rust 1.90.0, minimal profile, clippy, rustfmt, the musl target) is
#   installed as root under /opt/rust and read-only to `builder`. Its binaries are linked
#   into /usr/local/bin, so they are on PATH in sessions and in test runs (whose PATH is
#   builder_image.TEST_RUN_PATH) without rustup or RUSTUP_HOME.
# - The crates: `cargo vendor` of deps/Cargo.toml into /opt/cargo-vendor, read-only.
#   /.cargo/config.toml points crates-io at that copy and sets offline mode, so a build
#   needs no network (sessions are on the internal builder-net, test runs on none).
#   CARGO_HOME stays the default, the tmpfs home, so Cargo's own caches are writable.
# - Builds write target/ in the worktree; the factory keeps it out of git through the
#   app clone's .git/info/exclude (factory.yaml `builder.git_exclude`).

ARG BUILDER_IMAGE=factory-builder
FROM ${BUILDER_IMAGE}

USER root

ARG RUST_VERSION=1.90.0
ENV RUSTUP_HOME=/opt/rust/rustup \
    CARGO_HOME=/opt/rust/cargo

# A C toolchain and linker (Rust links with cc), OpenSSL headers for reqwest's default
# native-tls, musl-tools for the static release target, and procps for a `kill`
# executable that tests can spawn (the shell's builtin is not one; decision 0122).
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends gcc libc6-dev pkg-config libssl-dev musl-tools \
        procps; \
    rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o /tmp/rustup-init.sh; \
    sh /tmp/rustup-init.sh -y --no-modify-path --profile minimal \
        --default-toolchain "${RUST_VERSION}" -c clippy -c rustfmt \
        -t x86_64-unknown-linux-musl; \
    rm /tmp/rustup-init.sh; \
    toolchain="$(ls -d /opt/rust/rustup/toolchains/${RUST_VERSION}-*)"; \
    for bin in cargo rustc rustdoc cargo-clippy clippy-driver rustfmt cargo-fmt; do \
        ln -s "${toolchain}/bin/${bin}" "/usr/local/bin/${bin}"; \
    done; \
    rm -rf /opt/rust/cargo/registry

# deps/Cargo.lock fixes every vendored version, so a rebuild vendors the same crates; with
# no lock, `cargo vendor` took the newest and broke apps locked to the old set (0123).
COPY deps/ /opt/cargo-vendor-set/
RUN set -eux; \
    cd /opt/cargo-vendor-set; \
    /usr/local/bin/cargo vendor --locked /opt/cargo-vendor; \
    rm -rf /opt/rust/cargo/registry /opt/rust/cargo/git; \
    install -d -m 0755 /.cargo
COPY cargo-config.toml /.cargo/config.toml

# Prove the offline build works as `builder`: a throwaway copy of the vendor set builds
# with no network, and nothing in /opt is writable to it.
RUN set -eux; \
    chmod -R a+rX,go-w /opt/rust /opt/cargo-vendor /opt/cargo-vendor-set /.cargo; \
    install -d -o builder -g builder /tmp/vendor-check; \
    cp -r /opt/cargo-vendor-set/. /tmp/vendor-check/; \
    chown -R builder:builder /tmp/vendor-check; \
    su builder -s /bin/sh -c 'export HOME=/tmp/vendor-check-home CARGO_HOME=/tmp/vendor-check-home/.cargo PATH=/usr/local/bin:/usr/bin:/bin; cd /tmp/vendor-check && cargo check --all-targets'; \
    rm -rf /tmp/vendor-check /tmp/vendor-check-home

ENV RUSTUP_HOME= \
    CARGO_HOME=

USER builder
WORKDIR /workspace
