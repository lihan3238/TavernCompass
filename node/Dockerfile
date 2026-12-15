# Build from the repository root: docker build -f node/Dockerfile -t compassnode .
FROM python:3.12-slim
WORKDIR /app
COPY node/requirements.txt /app/node/requirements.txt
RUN pip install --no-cache-dir -r /app/node/requirements.txt
COPY taverncompass /app/taverncompass
COPY node/compassnode /app/node/compassnode
ENV PYTHONPATH=/app:/app/node COMPASSNODE_DB=/data/compassnode.sqlite
RUN useradd --system --uid 10001 compassnode && mkdir /data && chown compassnode /data
USER compassnode
VOLUME /data
EXPOSE 8000
# No access log: it would keep visitors' addresses.
CMD ["uvicorn", "compassnode.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
