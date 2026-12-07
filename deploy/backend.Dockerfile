# Backend image (FastAPI). Built from the locally present python:3.12.12-slim-bookworm (arm64).
# Dependencies are installed at BUILD time from uv.lock (operator step); the running container
# makes no outbound calls (CLAUDE.md rule 5). Not built yet: first build needs owner OK for the
# uv/PyPI download.
FROM python:3.12.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 UV_FROZEN=1
WORKDIR /app
RUN pip install --no-cache-dir "uv==0.13.10"
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --no-install-project
COPY services ./services
COPY scripts ./scripts
# The outbound detectors read the formulary (drug names, public data; no patient data).
COPY datasets/formulary ./datasets/formulary
RUN useradd --system --uid 10001 clinic && chown -R clinic /app
USER clinic
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "services.api.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers"]
