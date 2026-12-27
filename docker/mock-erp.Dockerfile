FROM python:3.12-slim

WORKDIR /app
# The generator is left out on purpose: with its seed, it could rebuild the answer key.
COPY pyproject.toml README.md ./
COPY src/invoice_desk src/invoice_desk
COPY src/mock_erp src/mock_erp
RUN pip install --no-cache-dir ".[erp]" && useradd --create-home --uid 10001 erp
USER erp

EXPOSE 8000
CMD ["uvicorn", "--factory", "mock_erp.app:create_app_from_env", "--host", "0.0.0.0", "--port", "8000"]
