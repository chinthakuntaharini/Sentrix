FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install python requirements
COPY requirements.txt .
RUN pip install --no-cache-dir flask boto3 python-dotenv

# Copy application files
COPY . .

EXPOSE 5000

ENV PORT=5000
ENV DATABASE_MODE=cloud

CMD ["python", "web/app.py"]
