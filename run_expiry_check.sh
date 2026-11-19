#!/bin/bash
set -euo pipefail

cd /home/ubuntu/bestBilling

CRON_SECRET="$(/home/ubuntu/bestBilling/venv/bin/python -c \
'from dotenv import dotenv_values; print(dotenv_values(".env")["CRON_SECRET"])')"

if [ -z "$CRON_SECRET" ]; then
    echo "CRON_SECRET missing"
    exit 1
fi

curl --fail --silent --show-error \
    -X POST \
    -H "X-Cron-Secret: ${CRON_SECRET}" \
    http://127.0.0.1:8001/api/deactivate-expired/
