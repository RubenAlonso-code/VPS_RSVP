# API and worker image (F0-02).
#
# Single image, two commands: the API runs Uvicorn, the worker runs Celery with the command
# overridden in compose.yaml. Keeping one image avoids two dependency trees drifting apart.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN groupadd --system --gid 10001 rsvp \
 && useradd --system --uid 10001 --gid rsvp --no-create-home rsvp

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=rsvp:rsvp app ./app

USER rsvp

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
