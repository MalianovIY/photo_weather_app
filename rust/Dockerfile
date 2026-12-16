# Target exact Debian 11 Bullseye (glibc 2.31, GTK 3.24) matching Raspberry Pi OS
FROM --platform=linux/amd64 debian:bullseye-slim

RUN printf 'deb http://archive.debian.org/debian bullseye main\ndeb http://archive.debian.org/debian-security bullseye-security main\n' > /etc/apt/sources.list && \
    printf 'Acquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/99no-check-valid && \
    dpkg --add-architecture armhf && \
    apt-get update && \
    apt-get install --assume-yes --no-install-recommends \
    ca-certificates \
    gcc \
    libc6-dev \
    gcc-arm-linux-gnueabihf \
    g++-arm-linux-gnueabihf \
    libc6-dev-armhf-cross \
    pkg-config \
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
    libx11-dev:armhf && \
    rm -rf /var/lib/apt/lists/*

ENV CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER=arm-linux-gnueabihf-gcc \
    CC_armv7_unknown_linux_gnueabihf=arm-linux-gnueabihf-gcc \
    CXX_armv7_unknown_linux_gnueabihf=arm-linux-gnueabihf-g++ \
    PKG_CONFIG_ALLOW_CROSS=1 \
    PKG_CONFIG_PATH=/usr/lib/arm-linux-gnueabihf/pkgconfig:/usr/share/pkgconfig \
    PKG_CONFIG_LIBDIR=/usr/lib/arm-linux-gnueabihf/pkgconfig:/usr/share/pkgconfig
