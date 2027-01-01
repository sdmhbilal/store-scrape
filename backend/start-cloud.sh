#!/bin/sh
# The host keeps no files, so the search index is filled from the database at every start.
# The API starts first, because visitors wait for it. Search follows about a minute later.
export PORT="${PORT:-8000}"

(
    # Wait until the API listens (state 0A), so that it gets the whole small CPU while it starts.
    until grep -q ":$(printf '%04X' "$PORT") [0-9A-F:]* 0A" /proc/net/tcp; do sleep 1; done
    alembic upgrade head
    mkdir -p /tmp/typesense
    typesense-server --data-dir /tmp/typesense --api-address 127.0.0.1 --api-port 8108 \
        --thread-pool-size 8 --num-collections-parallel-load 1 > /tmp/typesense.log 2>&1 &
    for attempt in $(seq 60); do
        python -m app.search.cli rebuild --no-record && exit 0
        sleep 5
    done
    echo "The search index could not be built" >&2
    tail -20 /tmp/typesense.log >&2
) &

exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
