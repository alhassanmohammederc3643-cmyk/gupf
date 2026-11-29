FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi uvicorn httpx pydantic
COPY libs ./libs
COPY services ./services
ENV PYTHONPATH=/app:/app/services
CMD ["uvicorn", "services.switch.app:app", "--host", "0.0.0.0", "--port", "8001"]
