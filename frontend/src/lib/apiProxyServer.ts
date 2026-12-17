import http from 'node:http';
import https from 'node:https';
import { Readable } from 'node:stream';
import {
  filterForwardResponseHeaders,
  TRUSTED_CLIENT_ADDRESS_HEADER,
} from './apiProxy';

const HOP_BY_HOP_REQUEST_HEADERS = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
  'host',
  'content-length',
  'accept-encoding',
  'x-forwarded-for',
  'x-forwarded-host',
  'x-forwarded-port',
  'x-forwarded-proto',
  TRUSTED_CLIENT_ADDRESS_HEADER,
]);

export interface UpstreamRequest {
  url: string;
  method: string;
  headers: Headers;
  body?: ArrayBuffer;
}

export interface UpstreamResponse {
  status: number;
  statusText: string;
  headers: Headers;
  body: ReadableStream<Uint8Array> | null;
}

/**
 * Forward through `node:http` instead of `fetch`: WHATWG fetch overwrites the
 * `Host` header with the upstream authority, which would make the business
 * backend's exact Host/Origin CSRF check see the wrong authority. `node:http`
 * preserves the browser's Host while still allowing the origin to match.
 */
export function forwardUpstreamRequest(request: UpstreamRequest): Promise<UpstreamResponse> {
  const url = new URL(request.url);
  const outgoing: Record<string, string | string[]> = {};

  request.headers.forEach((value, name) => {
    const lower = name.toLowerCase();
    if (HOP_BY_HOP_REQUEST_HEADERS.has(lower)) return;
    outgoing[lower] = value;
  });

  const originalHost = request.headers.get('host');
  if (originalHost) outgoing.host = originalHost;
  if (request.body) outgoing['content-length'] = String(request.body.byteLength);

  const transport = url.protocol === 'https:' ? https : http;
  const method = request.method.toUpperCase();

  return new Promise((resolve, reject) => {
    const upstreamRequest = transport.request(
      url,
      { method, headers: outgoing },
      (upstreamResponse) => {
        const headers = filterForwardResponseHeaders(
          new Headers(
            Object.entries(upstreamResponse.headers).flatMap(([name, value]) => {
              if (value === undefined) return [];
              return Array.isArray(value)
                ? value.map((item) => [name, item] as [string, string])
                : [[name, value] as [string, string]];
            }),
          ),
        );
        const setCookies = upstreamResponse.headers['set-cookie'];
        for (const cookie of setCookies ?? []) headers.append('set-cookie', cookie);

        const status = upstreamResponse.statusCode ?? 502;
        const noBody = method === 'HEAD' || status === 204 || status === 205 || status === 304;
        resolve({
          status,
          statusText: upstreamResponse.statusMessage ?? '',
          headers,
          body: noBody
            ? null
            : (Readable.toWeb(upstreamResponse) as unknown as ReadableStream<Uint8Array>),
        });
      },
    );
    upstreamRequest.on('error', reject);
    if (request.body) upstreamRequest.write(Buffer.from(request.body));
    upstreamRequest.end();
  });
}
