#!/usr/bin/env bash
# Fetch immutable inputs only. Build on amd64 with Docker Compose after this step.
set -euo pipefail
cd "$(dirname "$0")/../worker"
mkdir -p assets
check_digest() {
    if command -v sha256sum >/dev/null; then sha256sum -c -; else shasum -a 256 -c -; fi
}
fetch() {
    local file=$1 url=$2 expected=$3
    if ! test -f "$file"; then
        curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 --output "$file.part" "$url"
        echo "$expected  $file.part" | check_digest
        mv -n "$file.part" "$file"
    fi
    echo "$expected  $file" | check_digest
}
fetch assets/manga.tar.gz https://github.com/elboletaire/manga-downloader/releases/download/v28.2.0/manga-downloader-v28.2.0-linux-amd64.tar.gz 564bdff809f40a217151203055c807b63e470d18fdd99ef378c21d19b5dfb529
fetch assets/novel-downloader.tar.gz https://codeload.github.com/lingyi-ling/novel-downloader/tar.gz/refs/tags/v1.43.0 9ac90a0916fec7056581e0632c99f835617cad9907a0d17be496096cf7aeb128
"${PYTHON:-python3}" -m pip download --require-hashes --only-binary=:all: --dest assets \
    --implementation cp --python-version 3.12 --abi cp312 --abi abi3 --abi none \
    --platform manylinux_2_28_x86_64 --platform manylinux_2_27_x86_64 \
    --platform manylinux_2_17_x86_64 --platform manylinux2014_x86_64 -r requirements.lock
