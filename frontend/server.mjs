import { readFileSync, statSync } from 'node:fs';
import { createReadStream } from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import next from 'next';

const TRUSTED_CLIENT_ADDRESS_HEADER = 'x-otakuneko-client-address';

/**
 * Read-only Run Inspector is an independent static app. It is served from the
 * same trusted origin so its `/api/v2/*` calls keep the existing browser
 * authentication chain; Next continues to own every other path.
 */
const INSPECTOR_PREFIX = '/run-inspector/';
const INSPECTOR_DIR = process.env.OTAKUNEKO_INSPECTOR_DIR?.trim()
  ? path.resolve(process.env.OTAKUNEKO_INSPECTOR_DIR.trim())
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'run-inspector', 'dist');
const INSPECTOR_CONTENT_TYPES = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.woff', 'font/woff'],
  ['.woff2', 'font/woff2'],
  ['.map', 'application/json; charset=utf-8'],
  ['.txt', 'text/plain; charset=utf-8'],
  ['.webmanifest', 'application/manifest+json'],
]);

function inspectorFileFor(pathname) {
  const relative = pathname === INSPECTOR_PREFIX ? 'index.html' : pathname.slice(INSPECTOR_PREFIX.length);
  let decoded;
  try {
    decoded = decodeURIComponent(relative);
  } catch {
    return null;
  }
  if (!decoded || decoded.includes('\0')) return null;
  const target = path.resolve(INSPECTOR_DIR, decoded);
  if (target !== INSPECTOR_DIR && !target.startsWith(INSPECTOR_DIR + path.sep)) return null;
  return target;
}

function writeInspectorFile(request, response, filePath) {
  let info;
  try {
    info = statSync(filePath);
  } catch {
    return false;
  }
  if (!info.isFile()) return false;
  const immutable = filePath.startsWith(path.join(INSPECTOR_DIR, 'assets') + path.sep);
  const headers = {
    'Content-Type': INSPECTOR_CONTENT_TYPES.get(path.extname(filePath).toLowerCase()) ?? 'application/octet-stream',
    'Content-Length': String(info.size),
    'Cache-Control': immutable ? 'public, max-age=31536000, immutable' : 'no-cache',
  };
  response.writeHead(200, headers);
  if (request.method === 'HEAD') {
    response.end();
    return true;
  }
  createReadStream(filePath).on('error', () => response.destroy()).pipe(response);
  return true;
}

/**
 * Returns true when the request belongs to the Run Inspector and was handled.
 * When the independent build is missing the whole mount stays an ordinary 404
 * so the main application keeps working exactly as before.
 */
function serveInspector(request, response) {
  const url = new URL(request.url ?? '/', 'http://localhost');
  const pathname = url.pathname;
  if (pathname === '/run-inspector') {
    response.writeHead(308, { Location: `${INSPECTOR_PREFIX}${url.search}` });
    response.end();
    return true;
  }
  if (!pathname.startsWith(INSPECTOR_PREFIX)) return false;
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    response.writeHead(405, { Allow: 'GET, HEAD' });
    response.end();
    return true;
  }

  const filePath = inspectorFileFor(pathname);
  if (filePath && writeInspectorFile(request, response, filePath)) return true;

  // Deep links only use query parameters; extension-less paths fall back to the
  // app shell so hard refreshes keep working.
  if (!path.extname(pathname)) {
    const shell = path.join(INSPECTOR_DIR, 'index.html');
    if (writeInspectorFile(request, response, shell)) return true;
  }

  response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' });
  response.end('Run Inspector build is not mounted');
  return true;
}

const args = process.argv.slice(2);

function readArg(name) {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : undefined;
}

function normalizeClientAddress(value) {
  if (!value) return '';
  const mapped = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/i.exec(value);
  return mapped ? mapped[1] : value;
}

const hostname = readArg('--hostname') ?? readArg('-H') ?? process.env.HOSTNAME ?? '127.0.0.1';
const port = Number(readArg('--port') ?? readArg('-p') ?? process.env.PORT ?? 3100);
const dev = process.env.NODE_ENV !== 'production';
const plainHttpRaw = process.env.OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY?.trim().toLowerCase();
if (plainHttpRaw && plainHttpRaw !== 'true' && plainHttpRaw !== 'false') {
  throw new Error('OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY must be true or false');
}
const plainHttpBehindProxy = plainHttpRaw === 'true';
const tlsCertfile = process.env.OTAKUNEKO_FRONTEND_TLS_CERTFILE?.trim();
const tlsKeyfile = process.env.OTAKUNEKO_FRONTEND_TLS_KEYFILE?.trim();

if (Boolean(tlsCertfile) !== Boolean(tlsKeyfile)) {
  throw new Error('Set both OTAKUNEKO_FRONTEND_TLS_CERTFILE and OTAKUNEKO_FRONTEND_TLS_KEYFILE');
}
if (plainHttpBehindProxy && tlsCertfile) {
  throw new Error(
    'OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY cannot be combined with OTAKUNEKO_FRONTEND_TLS_* files',
  );
}
function isLoopbackListenHost(value) {
  const normalized = value.trim().toLowerCase().replace(/^\[|\]$/g, '');
  return normalized === 'localhost' || normalized === '::1' || /^127(?:\.\d{1,3}){3}$/.test(normalized);
}
if (!tlsCertfile && !plainHttpBehindProxy && !isLoopbackListenHost(hostname)) {
  throw new Error(
    'Refusing plain HTTP on a non-loopback hostname without OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY=true',
  );
}

const app = next({ dev, hostname, port });
await app.prepare();

const handle = app.getRequestHandler();
const upgradeHandler = app.getUpgradeHandler();

/**
 * Trusted same-origin front. The business proxy route reads the client
 * address from a header that only this server can set; any forwarding header
 * supplied by the browser is removed before Next/route handlers see it.
 */
function handleRequest(request, response) {
  for (const name of Object.keys(request.headers)) {
    if (name.toLowerCase().startsWith('x-otakuneko-')) {
      delete request.headers[name];
    }
  }
  for (const name of [
    'x-forwarded-for',
    'x-forwarded-host',
    'x-forwarded-port',
    'x-forwarded-proto',
    'forwarded',
    'x-real-ip',
    'x-client-ip',
  ]) {
    delete request.headers[name];
  }
  if (!request.socket.encrypted) {
    delete request.headers['x-model-credential'];
  }
  request.headers[TRUSTED_CLIENT_ADDRESS_HEADER] = normalizeClientAddress(
    request.socket.remoteAddress,
  );
  // The independent Run Inspector build lives under its own static namespace;
  // everything else (pages, /api/v2 proxy, assets) stays owned by Next.
  if (serveInspector(request, response)) return;
  void handle(request, response);
}

const server = tlsCertfile && tlsKeyfile
  ? https.createServer(
      { cert: readFileSync(tlsCertfile), key: readFileSync(tlsKeyfile) },
      handleRequest,
    )
  : http.createServer(handleRequest);

server.on('upgrade', (request, socket, head) => {
  upgradeHandler(request, socket, head);
});

server.listen(port, hostname, () => {
  const protocol = tlsCertfile ? 'https' : 'http';
  const browserHostname = tlsCertfile && hostname === '127.0.0.1' ? 'localhost' : hostname;
  const modeNote = plainHttpBehindProxy ? ' (plain HTTP behind trusted proxy)' : '';
  console.log(`[frontend] ready at ${protocol}://${browserHostname}:${port}${modeNote} (dev=${dev})`);
});
