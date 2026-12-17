FROM node:22-bookworm-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv
WORKDIR /app
COPY linux/install-packages.sh .
RUN printf 'APT::Install-Recommends "false";\n' > /etc/apt/apt.conf.d/99minimal && bash install-packages.sh
RUN for pkg in openbox novnc websockify x11vnc; do if dpkg-query -W "$pkg" 2>/dev/null; then exit 1; fi; done
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --group runtime --python 3.13 && uv pip check && .venv/bin/python -c "import psutil, websockets, PIL.Image, cdp_use"
WORKDIR /bf
RUN npm install --no-save --ignore-scripts playwright-core@1.58.2
COPY viewer_bundle.py ./
COPY remote-access/browserface.zip remote-access/
RUN /app/.venv/bin/python -c "from viewer_bundle import *; prepare_linux(Path('/opt/browserface/runtime'))"
COPY ci/viewer.mjs .
CMD ["node", "viewer.mjs"]
