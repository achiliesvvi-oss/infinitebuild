# InfiniteBuild server: REST API + job queue for AI agents and CI.
#   docker build -t infinitebuild .
#   docker compose -f deploy/docker-compose.yml up -d
# Android devices run as redroid containers next to this one (it drives them through the Docker
# socket and adb). Add --build-arg BROWSERS=1 to include headless Chromium for web tests.
FROM python:3.12-slim

ARG BROWSERS=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends adb docker.io git curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/infinitebuild
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY infinitebuild ./infinitebuild
COPY claude-plugin ./claude-plugin
RUN pip install --no-cache-dir . \
 && if [ "$BROWSERS" = "1" ]; then python -m playwright install --with-deps chromium; fi

ENV INFINITEBUILD_HOME=/data \
    INFINITEBUILD_BACKEND=redroid \
    PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8791 8787
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fs http://127.0.0.1:8791/health || exit 1
ENTRYPOINT ["infinitebuild"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8791"]
