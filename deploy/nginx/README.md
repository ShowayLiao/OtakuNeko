# Cloud Nginx edge

`compose.cloud.yml` mounts `templates/`, `snippets/` and `entrypoint.sh` into the official `nginx` image.

- `templates/default.conf.template` is rendered only when TLS material exists: either
  `OTAKUNEKO_TLS_CERTFILE`/`OTAKUNEKO_TLS_KEYFILE` (preview mkcert pair) or the Let's Encrypt
  files under `/etc/letsencrypt/live/$OTAKUNEKO_CERT_NAME/`.
- `templates/bootstrap-http.conf.template` is used before the first certificate is issued: it
  serves `/.well-known/acme-challenge/` from the shared `certbot-webroot` volume on port 80 and
  returns `503` for everything else. Run `sh deploy/certbot/issue-initial.sh` to obtain the certificate.
- `snippets/proxy_headers.conf` is the single static policy for headers sent to `backend`.
  `Host`, `X-Otakuneko-Proxy-Secret` and `X-Otakuneko-Client-Ip` are overwritten from
  env-rendered values / `$remote_addr`; browser-supplied forwarding headers are cleared.
- `snippets/sse_proxy.conf` disables buffering/cache and sets a 3600s read timeout for
  `/api/v2/agent/events`, Run event streams and inspector event streams.
- Route split: `/api/v2/auth/register`, `/api/v2/auth/login`, `/api/v2/auth/password/recover`
  use `auth_zone`; `/api/v2/trial/redeem` uses `trial_redeem_zone`; remaining `/api/v2/*`
  use `api_zone`; everything else goes to `frontend:3000`. Over-limit responses are `429`.

The container listens on 80/443; host publishing is controlled by `OTAKUNEKO_NGINX_*` in
`.env.cloud` (production defaults `0.0.0.0:80` / `0.0.0.0:443`) and by the preview override
(`127.0.0.1:8080` / `127.0.0.1:8443`).

The entrypoint validates the origin authority and the reverse-proxy secret before envsubst
substitutes them into the template. Use `openssl rand -hex 32` (or URL-safe base64) for the
secret; quote/expansion characters are rejected on purpose.

Nginx re-resolves `backend` and `frontend` through Docker DNS (`127.0.0.11`) for every
request, so recreating either container during release or rollback needs no Nginx restart.
A background reload every six hours picks up renewed Let's Encrypt certificates.
