FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WALLBOARD_HOST=0.0.0.0 \
    WALLBOARD_PORT=8088

WORKDIR /app
COPY app.py ./app.py
COPY static ./static

RUN groupadd --system --gid 10001 wallboard \
    && useradd --system --uid 10001 --gid wallboard --no-create-home wallboard

USER 10001:10001
EXPOSE 8088

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/api/health', timeout=2).read()" || exit 1

CMD ["python", "-u", "app.py"]
