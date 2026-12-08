FROM python:3.12-slim
ENV TZ=America/Fortaleza PYTHONUNBUFFERED=1 APP_DIR=/app STATE_DIR=/app/state
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini procps tzdata util-linux openssl \
      tesseract-ocr tesseract-ocr-por tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir 'pillow>=10,<13'
WORKDIR /app
# app/ é preparado por prepare.sh (cópia do código no momento do deploy + patch do host da ESPN)
COPY app/ /app/
COPY seed/ /app/seed/
COPY start.sh /usr/local/bin/start.sh
# O estado vive no volume (/app/state): data/ (Resenha) e clientes/ (um por cliente) viram symlinks.
RUN chmod +x /usr/local/bin/start.sh /app/*.sh \
 && mkdir -p /app/state \
 && rm -rf /app/data /app/clientes \
 && ln -s /app/state/data /app/data \
 && ln -s /app/state/clientes /app/clientes
ENTRYPOINT ["tini","--"]
CMD ["/usr/local/bin/start.sh"]
