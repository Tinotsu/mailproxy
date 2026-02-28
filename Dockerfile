FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mailproxy/ ./mailproxy/
COPY pyproject.toml setup.py README.md ./
RUN pip install --no-cache-dir .

RUN useradd -r -s /usr/sbin/nologin mailproxy
RUN mkdir -p /data/storage && chown -R mailproxy:mailproxy /data/storage /app

EXPOSE 25
USER mailproxy
CMD ["python", "-m", "mailproxy.server"]
