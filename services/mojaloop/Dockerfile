FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi>=0.110" "uvicorn>=0.29" "httpx>=0.27" "pydantic>=2.6"
COPY libs/ /app/libs/
COPY services/ /app/services/
ENV PYTHONPATH=/app:/app/libs
EXPOSE 8002
CMD ["uvicorn", "services.mojaloop.app:app", "--host", "0.0.0.0", "--port", "8002"]
