
# Use linux/amd64 platform explicitly to run on M1 Mac via Rosetta if native armv7 image is not compatible with toolchain
FROM --platform=linux/amd64 ghcr.io/cross-rs/armv7-unknown-linux-gnueabihf:edge

RUN dpkg --add-architecture armhf && \
    apt-get update && \
    apt-get install --assume-yes --no-install-recommends \
    libxcb-shape0-dev:armhf \
    libxcb-xfixes0-dev:armhf \
    libasound2-dev:armhf \
    libssl-dev:armhf \
    libgtk-3-dev:armhf \
    libcairo2-dev:armhf \
    libpango1.0-dev:armhf \
    libatk1.0-dev:armhf \
    libgdk-pixbuf2.0-dev:armhf \
    libfontconfig1-dev:armhf \
    libxcb1-dev:armhf \
    libx11-dev:armhf