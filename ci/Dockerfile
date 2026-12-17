FROM node:22-bookworm-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv
WORKDIR /app
COPY linux/install-packages.sh .
RUN printf 'APT::Install-Recommends "false";\n' > /etc/apt/apt.conf.d/99minimal && bash install-packages.sh
RUN for pkg in openbox novnc websockify x11vnc; do if dpkg-query -W "$pkg" 2>/dev/null; then exit 1; fi; done
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --group runtime --python 3.13 && uv pip check && .venv/bin/python -c "import psutil, websockets, PIL.Image, cdp_use"
WORKDIR /bf
RUN curl -fsSL --retry 2 https://github.com/tim-toothed/browserface/archive/479c79fb8475fcece67181d63462c2dd1ae28346.tar.gz -o bf.tar.gz && printf '%s  bf.tar.gz\n' f4b5775af4231bd10c6fd0a36dbcba00dc05abf96a4942d1e3383a73677c3fa1 | sha256sum -c - && tar xzf bf.tar.gz --strip-components=1 && npm ci && npm run build
RUN npm install --no-save --ignore-scripts playwright-core@1.58.2
COPY ci/viewer.mjs .
CMD ["node", "viewer.mjs"]
