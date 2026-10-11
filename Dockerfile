FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# System deps (kept minimal). Pango/HarfBuzz + Noto fonts: WeasyPrint PDF export (Arabic shaping, RTL).
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libffi8 \
    fonts-noto-core \
  && rm -rf /var/lib/apt/lists/*

# Install Python deps
COPY pyproject.toml /app/pyproject.toml
RUN pip install --no-cache-dir --upgrade pip \
  && pip install --no-cache-dir .

# Copy application code + data needed at runtime
COPY app /app/app
COPY data /app/data


EXPOSE 8000

# Production-ish default (simple).
# If you want gunicorn, see note in "How to run".
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
