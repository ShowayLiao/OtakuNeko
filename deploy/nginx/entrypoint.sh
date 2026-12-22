#!/bin/sh
# OtakuNeko Cloud Nginx entrypoint.
#
# Selects the TLS-capable config only when certificate material is present;
# otherwise renders the HTTP-only ACME bootstrap config. It validates the
# env-rendered values before they are substituted into Nginx configuration.
set -eu

TEMPLATE_DIR=/etc/nginx/cloud/templates
CONFIG_OUT=/etc/nginx/conf.d/default.conf
TLS_LINK_DIR=/etc/nginx/tls

fail() {
  echo "[nginx] $*" >&2
  exit 1
}

ORIGIN=${OTAKUNEKO_PUBLIC_ORIGIN:-}
SECRET=${OTAKUNEKO_REVERSE_PROXY_SECRET:-}
CERT_NAME=${OTAKUNEKO_CERT_NAME:-otakuneko}

[ -n "$ORIGIN" ] || fail "OTAKUNEKO_PUBLIC_ORIGIN is required"
[ -n "$SECRET" ] || fail "OTAKUNEKO_REVERSE_PROXY_SECRET is required"

case "$ORIGIN" in
  https://*) AUTHORITY=${ORIGIN#https://} ;;
  *) fail "OTAKUNEKO_PUBLIC_ORIGIN must be an https:// origin" ;;
esac
AUTHORITY=${AUTHORITY%/}
case "$AUTHORITY" in
  ""|*[!A-Za-z0-9.:-]*) fail "OTAKUNEKO_PUBLIC_ORIGIN has an invalid authority" ;;
esac
case "$CERT_NAME" in
  ""|*[!A-Za-z0-9._-]*) fail "OTAKUNEKO_CERT_NAME must use letters, digits, dot, underscore or hyphen" ;;
esac

# The same secret is copied into an Nginx quoted string by envsubst below.
# Keep it >=32 characters (backend requirement) and reject quote/expansion/syntax characters.
case "$SECRET" in
  *[!A-Za-z0-9._~+/=-]*) fail "OTAKUNEKO_REVERSE_PROXY_SECRET must use URL-safe/hex characters only" ;;
esac
[ "${#SECRET}" -ge 32 ] || fail "OTAKUNEKO_REVERSE_PROXY_SECRET must contain at least 32 characters"

export OTAKUNEKO_UPSTREAM_HOST="$AUTHORITY"

rm -rf "$TLS_LINK_DIR"
mkdir -p "$TLS_LINK_DIR"

tls_ready=0
if [ -n "${OTAKUNEKO_TLS_CERTFILE:-}" ] || [ -n "${OTAKUNEKO_TLS_KEYFILE:-}" ]; then
  [ -n "${OTAKUNEKO_TLS_CERTFILE:-}" ] && [ -n "${OTAKUNEKO_TLS_KEYFILE:-}" ] || fail "set both OTAKUNEKO_TLS_CERTFILE and OTAKUNEKO_TLS_KEYFILE"
  [ -r "$OTAKUNEKO_TLS_CERTFILE" ] || fail "OTAKUNEKO_TLS_CERTFILE is not readable"
  [ -r "$OTAKUNEKO_TLS_KEYFILE" ] || fail "OTAKUNEKO_TLS_KEYFILE is not readable"
  ln -s "$OTAKUNEKO_TLS_CERTFILE" "$TLS_LINK_DIR/fullchain.pem"
  ln -s "$OTAKUNEKO_TLS_KEYFILE" "$TLS_LINK_DIR/privkey.pem"
  tls_ready=1
elif [ -s "/etc/letsencrypt/live/$CERT_NAME/fullchain.pem" ] && [ -s "/etc/letsencrypt/live/$CERT_NAME/privkey.pem" ]; then
  ln -s "/etc/letsencrypt/live/$CERT_NAME/fullchain.pem" "$TLS_LINK_DIR/fullchain.pem"
  ln -s "/etc/letsencrypt/live/$CERT_NAME/privkey.pem" "$TLS_LINK_DIR/privkey.pem"
  tls_ready=1
fi

rm -f "$CONFIG_OUT"
if [ "$tls_ready" = 1 ]; then
  envsubst '${OTAKUNEKO_UPSTREAM_HOST} ${OTAKUNEKO_REVERSE_PROXY_SECRET}' \
    < "$TEMPLATE_DIR/default.conf.template" > "$CONFIG_OUT"
  # Pick up renewed certificates from the shared volume without a manual reload.
  (
    while :; do
      sleep 21600
      nginx -s reload >/dev/null 2>&1 || true
    done
  ) &
else
  echo "[nginx] no TLS certificate found; serving ACME webroot only until initial issuance completes" >&2
  envsubst '${OTAKUNEKO_UPSTREAM_HOST}' \
    < "$TEMPLATE_DIR/bootstrap-http.conf.template" > "$CONFIG_OUT"
fi

exec /docker-entrypoint.sh nginx -g 'daemon off;'
