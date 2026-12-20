# One image for everything that is Python: the backend, the patient monitor, the simulator and the
# demo set-up use the default target; `--target test` adds the dev tools and the tests (lesson 36/01).
FROM python:3.12-slim AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
RUN pip install .

COPY alembic.ini ./
COPY migrations ./migrations

# /demo is shared by the compose services: the credentials of the monitors, their buffers and the
# sequence numbers of the sensors. A named volume takes its owner from this directory.
RUN useradd --create-home --uid 10001 app && mkdir /demo && chown app /demo
USER app

EXPOSE 8000

# urlopen raises on 503, so the container turns unhealthy when the database is unreachable.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn pulseguard.main:app --host 0.0.0.0 --port 8000"]

# The test runner: the same code plus what `pytest -q` needs, as CI runs it. Not the default
# target of the compose services (`target: app`): the last stage is what a plain `docker build` makes.
FROM app AS test
USER root
COPY pyproject.toml ./
RUN pip install ".[dev]"
COPY . .
RUN chown -R app /app
USER app
CMD ["pytest", "-q"]
