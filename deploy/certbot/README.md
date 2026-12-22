# Cloud Certbot

The `certbot` compose service runs `renew-loop.sh`: every 12 hours it runs
`certbot renew --webroot --webroot-path /var/www/certbot`. Certificates and the ACME
webroot live in the shared `certbot-letsencrypt` and `certbot-webroot` volumes that
Nginx also mounts. Nginx reloads every 6 hours to pick up renewed certificates.

## Initial issuance

Prerequisites: DNS for the host in `OTAKUNEKO_PUBLIC_ORIGIN` points at the server, inbound
TCP 80 and 443 reach the host, `.env.cloud` exists with mode `0600`, and it includes
`OTAKUNEKO_PUBLIC_ORIGIN`, `OTAKUNEKO_CERTBOT_EMAIL` and optionally `OTAKUNEKO_CERT_NAME`
(default `otakuneko`).

From the repository root:

```sh
sh deploy/certbot/issue-initial.sh .env.cloud
```

The helper:

1. starts only `nginx` (HTTP bootstrap config, ACME webroot on port 80);
2. runs a one-off `certbot certonly --webroot --webroot-path /var/www/certbot` in the
   `certbot` service with the `certbot-letsencrypt` and `certbot-webroot` volumes;
3. restarts `nginx`, which now detects the real certificate and renders the HTTPS config.

Until step 3 succeeds, Nginx returns `503` for everything except ACME challenges. Renewals
are handled automatically by the `certbot` service and Nginx's six-hour reload loop; no
host cron entry, Docker socket mount, or `openssl` binary in the Nginx image is needed.
