# Perception Cockpit: standard-library Python, no dependencies to install.
FROM python:3.12-slim
WORKDIR /app
COPY run.py ./
COPY cockpit/ cockpit/
COPY web/ web/
ENV COCKPIT_BIND=0.0.0.0 \
    COCKPIT_PORT=8787 \
    COCKPIT_AUTH=app \
    COCKPIT_DATA_DIR=/data \
    PYTHONUNBUFFERED=1
RUN mkdir -p /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8787/api/health',timeout=4)"
CMD ["python", "run.py"]
