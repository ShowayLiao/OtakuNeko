#!/bin/sh
# Issue the first Let's Encrypt certificate for OtakuNeko Cloud using the
# webroot challenge served by the compose Nginx service.
#
# Usage (from the repository root):
#   sh deploy/certbot/issue-initial.sh [env-file]
#
# env-file defaults to .env.cloud. Required in it (or exported beforehand):
#   OTAKUNEKO_PUBLIC_ORIGIN=https://your.domain
#   OTAKUNEKO_CERTBOT_EMAIL=ops@your.domain
# Optional: OTAKUNEKO_CERT_NAME (default otakuneko), OTAKUNEKO_NGINX_HTTP_PORT (default 80).
# DNS must already point at this host and port 80 must be reachable from the Internet.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
ENV_FILE=${1:-.env.cloud}
case "$ENV_FILE" in
  /*|[A-Za-z]:[\\/]*) ENV_PATH=$ENV_FILE ;;
  *) ENV_PATH="$ROOT_DIR/$ENV_FILE" ;;
esac
[ -f "$ENV_PATH" ] || { echo "[certbot] env file not found: $ENV_PATH" >&2; exit 1; }

read_env() {
  awk -F= -v key="$1" '$1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }' "$ENV_PATH"
}

ORIGIN=${OTAKUNEKO_PUBLIC_ORIGIN:-$(read_env OTAKUNEKO_PUBLIC_ORIGIN)}
EMAIL=${OTAKUNEKO_CERTBOT_EMAIL:-$(read_env OTAKUNEKO_CERTBOT_EMAIL)}
CERT_NAME=${OTAKUNEKO_CERT_NAME:-$(read_env OTAKUNEKO_CERT_NAME)}
CERT_NAME=${CERT_NAME:-otakuneko}

case "$ORIGIN" in
  https://*) DOMAIN=${ORIGIN#https://} ;;
  *) echo "[certbot] OTAKUNEKO_PUBLIC_ORIGIN must be an https:// origin" >&2; exit 1 ;;
esac
DOMAIN=${DOMAIN%%/*}
DOMAIN=${DOMAIN%%:*}
case "$DOMAIN" in
  ""|*[!A-Za-z0-9.-]*) echo "[certbot] could not derive a DNS domain from OTAKUNEKO_PUBLIC_ORIGIN" >&2; exit 1 ;;
esac
case "$EMAIL" in
  ""|*[!A-Za-z0-9._%+@-]*) echo "[certbot] set OTAKUNEKO_CERTBOT_EMAIL in the env file or environment" >&2; exit 1 ;;
esac
case "$CERT_NAME" in
  ""|*[!A-Za-z0-9._-]*) echo "[certbot] OTAKUNEKO_CERT_NAME must use letters, digits, dot, underscore or hyphen" >&2; exit 1 ;;
esac

compose() {
  docker compose --env-file "$ENV_PATH" -f "$ROOT_DIR/compose.cloud.yml" "$@"
}

echo "[certbot] starting nginx for the ACME webroot challenge..."
compose up -d --no-deps nginx
sleep 2

echo "[certbot] requesting certificate for $DOMAIN (cert-name $CERT_NAME)..."
compose run --rm --no-deps --entrypoint certbot certbot certonly \
  --webroot --webroot-path /var/www/certbot \
  --cert-name "$CERT_NAME" --domain "$DOMAIN" \
  --email "$EMAIL" --agree-tos --no-eff-email --non-interactive

echo "[certbot] restarting nginx to load the issued certificate..."
compose restart nginx
echo "[certbot] done. Certificate name: $CERT_NAME"
