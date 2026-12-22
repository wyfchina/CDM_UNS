FROM python:3.9-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install --no-cache-dir \
    "fastapi>=0.115,<1.0" \
    "uvicorn>=0.32,<1.0" \
    "paho-mqtt>=2.1,<3.0"

COPY simulator /app/simulator

EXPOSE 8080

CMD ["uvicorn", "simulator.app:app", "--host", "0.0.0.0", "--port", "8080"]