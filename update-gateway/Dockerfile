FROM python:3.12-slim

WORKDIR /app
COPY gateway_core.py server.py ./
COPY static ./static

ENV UMEKO_GATEWAY_HOST=0.0.0.0 \
    UMEKO_GATEWAY_PORT=8090 \
    UMEKO_GATEWAY_DATA_DIR=/data \
    PYTHONUNBUFFERED=1

VOLUME ["/data"]
EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=3)"

CMD ["python", "server.py"]
