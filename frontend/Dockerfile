FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir \
    fastapi==0.115.12 \
    uvicorn==0.34.3 \
    jinja2==3.1.6 \
    httpx==0.28.1 \
    && useradd -u 10001 -m appuser

COPY --chown=appuser:appuser app.py /app/app.py
COPY --chown=appuser:appuser templates /app/templates

USER appuser

EXPOSE 8001

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001"]
