#!/bin/sh
# OtakuNeko Cloud Certbot renewal loop.
# Renewal uses the shared webroot volume; Nginx reloads certificates every 6h.
set -u
trap 'exit 0' TERM INT

while :; do
  if ! certbot renew --webroot --webroot-path /var/www/certbot --non-interactive --quiet; then
    echo "[certbot] renewal attempt failed; will retry on the next cycle" >&2
  fi
  sleep 43200 &
  wait $! || true
done
