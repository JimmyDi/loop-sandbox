FROM python:3.15-slim
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG APT_MIRROR=https://deb.debian.org
RUN sed -i "s|http://deb.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
        fonts-noto-cjk xvfb xdotool python3-gi python3-gi-cairo gir1.2-webkit2-4.1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 worker && mkdir -p /workspace && chown worker:worker /workspace
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.7.6 && uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt && pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt
COPY src/loop_sandbox/__init__.py ./src/loop_sandbox/__init__.py
COPY src/loop_sandbox/contracts ./src/loop_sandbox/contracts
COPY src/loop_sandbox/worker ./src/loop_sandbox/worker
ENV PYTHONPATH=/app/src HOME=/tmp DISPLAY=:99
LABEL org.opencontainers.image.source="https://github.com/JimmyDi/loop-sandbox" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.title="Loop Sandbox worker"
COPY --chmod=755 docker/worker-entrypoint.sh /usr/local/bin/loop-worker
USER worker
CMD ["/usr/local/bin/loop-worker"]
