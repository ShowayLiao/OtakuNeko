import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, rmdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const certificateDirectory = mkdtempSync(join(tmpdir(), "otakuneko-e2e-tls-"));
const certfile = join(certificateDirectory, "localhost.crt");
const keyfile = join(certificateDirectory, "localhost.key");
try {
  execFileSync(process.env.E2E_OPENSSL ?? "openssl", [
    "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "1",
    "-subj", "/CN=127.0.0.1",
    "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost",
    "-out", certfile, "-keyout", keyfile,
  ], { stdio: "ignore" });
  process.env.OTAKUNEKO_FRONTEND_TLS_CERTFILE = certfile;
  process.env.OTAKUNEKO_FRONTEND_TLS_KEYFILE = keyfile;
  await import("../../server.mjs");
} finally {
  rmSync(certfile, { force: true });
  rmSync(keyfile, { force: true });
  rmdirSync(certificateDirectory);
}
