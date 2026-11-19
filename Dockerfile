# Auger - local EDA workbench. One container, no internet needed at run time.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AUGER_DATA=/data \
    AUGER_PORT=8321 \
    HOME=/tmp

WORKDIR /srv

# Dependencies first so code edits rebuild in seconds. Wheels only: no compiler in the image.
COPY requirements.txt .
RUN pip install --only-binary :all: -r requirements.txt

COPY app ./app

# Run as an ordinary user; /data is where EDAs are kept (a folder of the Mac, see compose.yaml).
# HOME is /tmp so that the app also runs as the Mac's own user, who has no home in the image.
RUN useradd --uid 10001 --create-home app \
    && mkdir -p /data \
    && chown app:app /data \
    && python -m compileall -q app
USER app
VOLUME /data
EXPOSE 8321

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8321/api/health', timeout=2).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8321", "--no-access-log"]
