FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -M -u 10002 app && mkdir /app/data && chown app /app/data
COPY shelf ./shelf
COPY samples ./samples
USER app
CMD ["uvicorn","shelf.app:app","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers"]
