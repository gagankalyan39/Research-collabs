FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install PyTorch CPU wheel and project dependencies in a cached layer
COPY pyproject.toml README.md ./
RUN pip install --upgrade pip && \
    pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.3.0" && \
    pip install \
      "fastapi>=0.115.0" \
      "httpx>=0.27.0" \
      "pgvector>=0.3.6" \
      "psycopg[binary]>=3.2.0" \
      "pydantic>=2.8.0" \
      "pydantic-settings>=2.4.0" \
      "pymupdf>=1.24.0" \
      "python-multipart>=0.0.9" \
      "rich>=13.7.0" \
      "sentence-transformers>=3.0.0" \
      "streamlit>=1.38.0" \
      "typer>=0.12.0" \
      "uvicorn[standard]>=0.30.0" \
      "websockets>=13.0" \
      "pytest>=8.0.0"

# Add SQLAlchemy, Alembic, Data Mining libraries, and Tesseract OCR in an additive layer so PyTorch stays cached
RUN apt-get update && \
    apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && \
    rm -rf /var/lib/apt/lists/* && \
    pip install "sqlalchemy>=2.0.0" "alembic>=1.13.0" && \
    pip install "duckdb>=1.1.0" "datasketch>=1.6.5" "mlxtend>=0.23.0" "networkx>=3.3" "pandas>=2.2.0" "pyarrow>=17.0.0" "scikit-learn>=1.5.0"

COPY src ./src
COPY tests ./tests
COPY alembic.ini ./
COPY alembic ./alembic
COPY frontend/dist ./frontend/dist
RUN pip install --no-deps -e .

ENTRYPOINT ["research-pipeline"]
CMD ["--help"]
