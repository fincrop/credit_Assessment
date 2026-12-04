/**
 * Server-side access to the FastAPI gateway (backend/app.py) for any component.
 *
 * The browser never sees the service key or the tenant: the Next.js route adds
 * `X-API-Key` (PIPELINE_API_SERVICE_KEY / API_SERVICE_KEY) and `X-Tenant`
 * (FI_TENANT, default "default") here, after checking the console session.
 */

import { NextRequest, NextResponse } from 'next/server';
import { verifyJWT } from './jwt';

export interface ConsoleUser {
  id: string;
  email: string;
  role?: string;
  org_id?: string | null;
  org_role?: 'head' | 'member' | null;
}

export async function requireConsoleUser(
  req: NextRequest
): Promise<{ user: ConsoleUser } | { response: NextResponse }> {
  const token = req.cookies.get('auth-token')?.value;
  const payload = token ? await verifyJWT(token) : null;
  if (!payload?.email) {
    return { response: NextResponse.json({ error: 'Unauthorized' }, { status: 401 }) };
  }
  return {
    user: {
      id: String(payload.id ?? ''),
      email: String(payload.email),
      role: payload.role,
      org_id: payload.org_id ?? null,
      org_role: payload.org_role ?? null,
    },
  };
}

export function gatewayBaseUrl(): string | null {
  const raw = (process.env.PIPELINE_API_URL || process.env.ASSESSMENT_API_URL || '').trim();
  return raw ? raw.replace(/\/$/, '') : null;
}

export function gatewayHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  const key = (process.env.PIPELINE_API_SERVICE_KEY || process.env.API_SERVICE_KEY || '').trim();
  if (key) headers['X-API-Key'] = key;
  headers['X-Tenant'] = (process.env.FI_TENANT || 'default').trim() || 'default';
  return headers;
}

/** Forward one request to the gateway and stream the answer back (JSON or binary). */
export async function forwardToGateway(
  req: NextRequest,
  upstreamPath: string,
  timeoutMs = Number(process.env.PIPELINE_DOWNLOAD_TIMEOUT_MS || 120000),
  /** Extra headers, e.g. the caller's Farm Monitoring scope (lib/ownerScope farmScopeHeaders). */
  extraHeaders: Record<string, string> = {}
): Promise<NextResponse> {
  const base = gatewayBaseUrl();
  if (!base) {
    return NextResponse.json(
      { error: 'No backend configured. Set PIPELINE_API_URL to the FastAPI gateway.' },
      { status: 503 }
    );
  }
  const query = req.nextUrl.search || '';
  const init: RequestInit = {
    method: req.method,
    headers: gatewayHeaders({ ...(req.method === 'GET' ? {} : { 'Content-Type': 'application/json' }), ...extraHeaders }),
    signal: AbortSignal.timeout(timeoutMs),
  };
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    init.body = await req.text();
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${base}${upstreamPath}${query}`, init);
  } catch (e) {
    return NextResponse.json(
      { error: `Could not reach the backend. ${e instanceof Error ? e.message : ''}`.trim() },
      { status: 502 }
    );
  }
  const contentType = upstream.headers.get('Content-Type') || 'application/json';
  // Archived raster previews and their hover grids are immutable per URL and the gateway marks
  // them "private, max-age=…": keep that so stepping dates does not refetch. Everything else no-store.
  const upstreamCache = upstream.headers.get('Cache-Control');
  const headers: Record<string, string> = {
    'Content-Type': contentType,
    'Cache-Control': upstreamCache && upstreamCache.startsWith('private, max-age=') ? upstreamCache : 'private, no-store',
  };
  const disposition = upstream.headers.get('Content-Disposition');
  if (disposition) headers['Content-Disposition'] = disposition;
  return new NextResponse(upstream.body, { status: upstream.status, headers });
}
