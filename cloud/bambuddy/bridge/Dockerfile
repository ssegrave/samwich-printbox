# PrintBox bridge (docs/CLOUD.md stage 4.3). Built on the instance by docker compose.
FROM python:3.13-slim
RUN pip install --no-cache-dir "boto3>=1.35,<2"
COPY bridge.py /app/bridge.py
# Unprivileged user; owns the API key file on the host (chown 10001).
USER 10001:10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/bridge.py"]
