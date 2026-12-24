#!/usr/bin/env bash
# Run from backend/. Only ephemeral, synthetic data on random loopback ports.
set -euo pipefail
pg=""
es=""
cleanup() {
    if [[ -n "$pg" ]]; then docker rm -fv "$pg" >/dev/null; fi
    if [[ -n "$es" ]]; then docker rm -fv "$es" >/dev/null; fi
}
trap cleanup EXIT
pg=$(docker run -d --memory=2g --cpus=2 -p 127.0.0.1::5432 \
    -e POSTGRES_HOST_AUTH_METHOD=trust postgres@sha256:0d938e975177bef9f1f61f3f9dbcf2e0aa0a139568f66d3415ed8892eb97f6ac)
es=$(docker run -d --memory=2g --cpus=2 -p 127.0.0.1::9200 \
    -e discovery.type=single-node -e xpack.security.enabled=false \
    -e ingest.geoip.downloader.enabled=false -e "ES_JAVA_OPTS=-Xms512m -Xmx512m" \
    docker.elastic.co/elasticsearch/elasticsearch@sha256:224c75e346bd745ce908f06a1cbad7bf10988961dcdcdfccb22556b3f856b3f0)
pg_port=$(docker port "$pg" 5432/tcp | cut -d: -f2)
es_port=$(docker port "$es" 9200/tcp | cut -d: -f2)
for _ in {1..120}; do
    if curl --noproxy "*" --max-time 3 -fs "http://127.0.0.1:$es_port/_cluster/health?wait_for_status=yellow" >/dev/null &&
        docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then
        uv run --no-sync python "$(dirname "$0")/lookup.py" "$pg" "$pg_port" "$es" "$es_port"
        exit
    fi
    sleep 1
done
echo "Databases did not start in time" >&2
docker logs --tail 10 "$es" >&2
exit 1
