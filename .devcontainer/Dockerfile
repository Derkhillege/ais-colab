FROM mcr.microsoft.com/devcontainers/python:3.13

# Install system dependencies for CGAL C++ extensions and geospatial libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libcgal-dev \
    libboost-dev \
    libgmp-dev \
    libmpfr-dev \
    libgdal-dev \
    gdal-bin \
    libgeos-dev \
    libproj-dev \
    git \
    curl \
    p7zip-full \
    && rm -rf /var/lib/apt/lists/*

# GitHub CLI: the issue tracker runs on it (docs/agents/issue-tracker.md).
# Pinned and checksum-verified rather than added as a third-party apt source.
RUN curl -fsSL -o /tmp/gh.tar.gz \
      https://github.com/cli/cli/releases/download/v2.106.0/gh_2.106.0_linux_amd64.tar.gz \
 && echo "a476449fa9625413c54a3734eded62e9e480e49f421ff08e7f3b3879c059a033  /tmp/gh.tar.gz" \
      | sha256sum -c - \
 && tar -xzf /tmp/gh.tar.gz -C /tmp \
 && install -m 0755 /tmp/gh_2.106.0_linux_amd64/bin/gh /usr/local/bin/gh \
 && rm -rf /tmp/gh.tar.gz /tmp/gh_2.106.0_linux_amd64

# Install uv using the official image
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Keep container virtualenv isolated in container user home to prevent host-mount collisions
ENV UV_PROJECT_ENVIRONMENT=/home/vscode/.venv
ENV PATH="/home/vscode/.venv/bin:${PATH}"
ENV UV_LINK_MODE=copy
