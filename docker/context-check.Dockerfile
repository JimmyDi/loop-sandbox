FROM python:3.15-slim
RUN --mount=type=bind,source=.,target=/context python -B /context/scripts/check_docker_context.py /context
