FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

# Reads PriceCharting pages. The checksum is the one GitHub publishes for this release.
ADD --checksum=sha256:f1188c1a3b1ef70d56d594beebbb34b693ff89c280fa073820ad019ed555a02c \
    https://github.com/h4ckf0r0day/obscura/releases/download/v0.2.6/obscura-x86_64-linux-no-render.tar.gz \
    /tmp/obscura.tar.gz
RUN mkdir /opt/obscura \
    && tar -xzf /tmp/obscura.tar.gz -C /opt/obscura \
    && rm /tmp/obscura.tar.gz \
    && ln -s "$(find /opt/obscura -type f -name obscura | head -n 1)" /usr/local/bin/obscura \
    && obscura --version

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 99:100 is nobody:users on Unraid, the usual owner of appdata.
RUN mkdir /data && chown 99:100 /data
USER 99:100

EXPOSE 8085

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8085/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8085"]
