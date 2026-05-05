#!/bin/bash
set -e

REWARD_FILE="/logs/verifier/reward.txt"
mkdir -p /logs/verifier /app/output

# Wait for MariaDB if not yet ready
for i in $(seq 1 15); do
    mysqladmin -h 127.0.0.1 -u root ping --silent 2>/dev/null && break
    sleep 2
done

if [ ! -f "/app/output/results.json" ]; then
    echo "Agent produced no results.json" >&2
    echo "0.0" > "$REWARD_FILE"
    exit 0
fi

# Run golden SQL -> TSV
MYSQL_PWD="asdeIa8\$" mysql -h 127.0.0.1 -u readonly --batch lts_analytics < /tests/golden.sql > /tmp/golden.tsv 2>/tmp/golden_err.txt
if [ $? -ne 0 ]; then
    echo "Golden SQL failed: $(cat /tmp/golden_err.txt)" >&2
    echo "0.0" > "$REWARD_FILE"
    exit 0
fi

python3 /tests/test.py /app/output/results.json /tmp/golden.tsv

