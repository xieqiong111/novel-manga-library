FROM python:3.12-slim-bookworm AS prepare
WORKDIR /prepare
COPY assets/ ./assets/
COPY requirements.lock .
RUN echo "564bdff809f40a217151203055c807b63e470d18fdd99ef378c21d19b5dfb529  assets/manga.tar.gz" | sha256sum -c - && \
    echo "9ac90a0916fec7056581e0632c99f835617cad9907a0d17be496096cf7aeb128  assets/novel-downloader.tar.gz" | sha256sum -c - && \
    mkdir -p /engines/manga /engines/novel && \
    tar xzf assets/manga.tar.gz -C /engines/manga manga-downloader LICENSE README.md && \
    tar xzf assets/novel-downloader.tar.gz -C /engines/novel --strip-components=1 \
      novel-downloader-1.43.0/src/novel_downloader novel-downloader-1.43.0/LICENSE && \
    python -m pip install --no-index --find-links assets --require-hashes -r requirements.lock --target /engines/packages
FROM python:3.12-slim-bookworm
COPY --from=prepare /engines /engines
ENV PATH="/engines/manga:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH="/engines/novel/src:/engines/packages" HOME=/cache NOVEL_HOME=/cache/novel
WORKDIR /app
COPY --chmod=644 *.py ./
RUN python -c 'import service, manga, novel' && manga-downloader --version
USER 1001:1001
CMD ["python","service.py"]
