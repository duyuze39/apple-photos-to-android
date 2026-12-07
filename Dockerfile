# syntax=docker/dockerfile:1

FROM python:3.12-slim-bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    curl \
    git \
    nasm \
    ninja-build \
    && rm -rf /var/lib/apt/lists/*

# Build Google libultrahdr v2.0.0 reference tool (ultrahdr_app)
RUN git clone --depth 1 --branch v2.0.0 https://github.com/google/libultrahdr.git /tmp/libultrahdr \
    && cmake -G Ninja -S /tmp/libultrahdr -B /tmp/libultrahdr-build \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF \
        -DUHDR_BUILD_DEPS=1 \
        -DUHDR_BUILD_TESTS=0 \
        -DUHDR_ENABLE_HEIF=OFF \
        -DUHDR_ENABLE_AVIF=OFF \
        -DUHDR_WRITE_XMP=ON \
        -DUHDR_WRITE_ISO=ON \
    && cmake --build /tmp/libultrahdr-build --target ultrahdr_app --parallel \
    && UHDR_BIN="$(find /tmp/libultrahdr-build -type f -name ultrahdr_app -executable | head -n 1)" \
    && test -n "$UHDR_BIN" \
    && install -m 0755 "$UHDR_BIN" /usr/local/bin/ultrahdr_app \
    && rm -rf /tmp/libultrahdr /tmp/libultrahdr-build

# Fetch pinned ExifTool >= 13.49 (13.49+ fixes HEIC Motion Photo rewrites)
ARG EXIFTOOL_VERSION=13.59
RUN curl -fsSL "https://github.com/exiftool/exiftool/archive/refs/tags/${EXIFTOOL_VERSION}.tar.gz" \
    -o /tmp/exiftool.tar.gz \
    && mkdir -p /tmp/exiftool \
    && tar -xzf /tmp/exiftool.tar.gz --strip-components=1 -C /tmp/exiftool \
    && rm /tmp/exiftool.tar.gz

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    make \
    perl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local/bin/ultrahdr_app /usr/local/bin/ultrahdr_app
COPY --from=builder /tmp/exiftool /tmp/exiftool

RUN cd /tmp/exiftool \
    && perl Makefile.PL \
    && make install \
    && rm -rf /tmp/exiftool \
    && apt-get purge -y --auto-remove make \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml LICENSE README.md ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && ap2a doctor

WORKDIR /data
ENTRYPOINT ["ap2a"]
CMD ["--help"]
