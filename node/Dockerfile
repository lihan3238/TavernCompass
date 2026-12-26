# Build from the repository root: docker build -f node/Dockerfile -t compassnode .

# The web app, rebuilt from node/web: the image never depends on the committed build being fresh.
FROM node:26-slim AS web
RUN npm install --global pnpm@12.29.0
WORKDIR /build/web
COPY node/web/package.json node/web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY node/web/vite.config.ts node/web/tsconfig.json ./
COPY node/web/src ./src
COPY node/web/static ./static
RUN pnpm build

FROM python:3.12-slim
WORKDIR /app
COPY node/requirements.txt /app/node/requirements.txt
RUN pip install --no-cache-dir -r /app/node/requirements.txt
COPY taverncompass /app/taverncompass
COPY node/run.py /app/node/run.py
COPY node/compassnode /app/node/compassnode
RUN rm -rf /app/node/compassnode/static
COPY --from=web /build/compassnode/static /app/node/compassnode/static
# The version: when these files were put together. A release made later is newer, and the node changes to it by itself.
RUN date -u +%Y%m%d.%H%M > /app/BUILD
# For `python -m compassnode ...` in the container: the program run.py has running, else the image's.
ENV PYTHONPATH=/data/programs/current/site:/data/programs/current:/data/programs/current/node:/app:/app/node \
    COMPASSNODE_DB=/data/compassnode.sqlite
RUN useradd --system --uid 10001 compassnode && mkdir /data && chown compassnode /data
USER compassnode
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s CMD ["python", "-c", \
    "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8000/healthz', timeout=4)"]
# Not /app: `python -m` looks in the working directory first, and would mix the image's modules with the running program's.
WORKDIR /data
# No access log: it would keep visitors' addresses.
CMD ["python", "/app/node/run.py", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
