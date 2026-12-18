import type { NextRequest } from 'next/server';
import {
  buildUpstreamUrl,
  filterForwardRequestHeaders,
  shouldBlockExternalAuth,
  shouldBlockLocalAuth,
  TRUSTED_CLIENT_ADDRESS_HEADER,
} from '@/lib/apiProxy';
import { forwardUpstreamRequest } from '@/lib/apiProxyServer';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const API_PROXY_URL = (process.env.API_PROXY_URL || 'http://127.0.0.1:18000').replace(/\/+$/, '');
const FRONTEND_PROXY_SECRET = process.env.OTAKUNEKO_FRONTEND_PROXY_SECRET?.trim();
const LOCAL_ONLY_MODE = process.env.OTAKUNEKO_LOCAL_ONLY_MODE === 'true';

const FORWARDED_METHODS = new Set(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']);

function errorResponse(status: number, code: string): Response {
  return Response.json(
    { error: { code } },
    { status, headers: { 'cache-control': 'no-store' } },
  );
}

async function proxy(request: NextRequest, segments: string[]): Promise<Response> {
  if (segments[0] !== 'v2') {
    return errorResponse(404, 'not_found');
  }

  if (shouldBlockExternalAuth(segments)) {
    return errorResponse(404, 'not_found');
  }

  const trustedClientAddress = request.headers.get(TRUSTED_CLIENT_ADDRESS_HEADER);
  if (
    shouldBlockLocalAuth(
      segments,
      trustedClientAddress,
      request.headers.get('host'),
      request.headers.get('origin'),
      LOCAL_ONLY_MODE,
    )
  ) {
    return errorResponse(403, 'local_setup_loopback_only');
  }

  const method = request.method.toUpperCase();
  if (!FORWARDED_METHODS.has(method)) {
    return errorResponse(405, 'method_not_allowed');
  }

  const headers = filterForwardRequestHeaders(request.headers, {
    method,
    protocol: request.nextUrl.protocol,
    segments,
  });
  headers.set('x-otakuneko-forwarded-by', 'frontend-proxy');
  if (FRONTEND_PROXY_SECRET) {
    headers.set('x-otakuneko-frontend-proxy-secret', FRONTEND_PROXY_SECRET);
  }
  // `filterForwardRequestHeaders` drops Host; forward the exact browser Host
  // so the backend's Origin/Host CSRF comparison sees the real authority.
  const host = request.headers.get('host');
  if (host) headers.set('host', host);

  const body =
    method === 'GET' || method === 'HEAD' ? undefined : await request.arrayBuffer();

  try {
    const upstream = await forwardUpstreamRequest({
      url: buildUpstreamUrl(API_PROXY_URL, segments, request.nextUrl.search),
      method,
      headers,
      body,
    });
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: upstream.headers,
    });
  } catch {
    return errorResponse(502, 'backend_unavailable');
  }
}

async function handle(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  return proxy(request, path);
}

export function GET(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}

export function POST(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}

export function PUT(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}

export function PATCH(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}

export function DELETE(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}

export function OPTIONS(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return handle(request, context);
}
