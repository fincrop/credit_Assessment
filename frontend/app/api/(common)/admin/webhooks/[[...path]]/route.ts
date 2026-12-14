import { NextRequest, NextResponse } from 'next/server';
import { forwardToGateway, requireConsoleUser } from '../../../../../lib/pipelineProxy';
import { normalizeRole } from '../../../../../lib/access';

/**
 * Webhooks proxy (WP8), Super Admin only: /api/admin/webhooks/<path> -> gateway /v1/webhooks.
 *
 *   (none)          GET list, POST create (the secret is returned once)
 *   deliveries      GET the delivery log (?status=&limit=)
 *   dispatch        POST retry pending alert.created deliveries now
 *   <id>            DELETE deactivate
 *   <id>/test       POST send a signed ping
 *
 * Anything else is refused. The proxy guard (proxy.ts) already limits /api/admin to admins;
 * the role is checked again here because this route manages outbound credentials.
 */
const ID = '[A-Za-z0-9_-]{3,80}';
const RULES: Array<{ re: RegExp; methods: string[]; upstream: (m: RegExpMatchArray) => string }> = [
  { re: /^$/, methods: ['GET', 'POST'], upstream: () => '/v1/webhooks' },
  { re: /^deliveries$/, methods: ['GET'], upstream: () => '/v1/webhooks/deliveries' },
  { re: /^dispatch$/, methods: ['POST'], upstream: () => '/v1/webhooks/dispatch' },
  { re: new RegExp(`^(${ID})$`), methods: ['DELETE'], upstream: (m) => `/v1/webhooks/${m[1]}` },
  { re: new RegExp(`^(${ID})/test$`), methods: ['POST'], upstream: (m) => `/v1/webhooks/${m[1]}/test` },
];

async function handle(req: NextRequest, context: { params: Promise<{ path?: string[] }> }) {
  const auth = await requireConsoleUser(req);
  if ('response' in auth) return auth.response;
  if (normalizeRole(auth.user.role) !== 'super_admin') {
    return NextResponse.json({ error: 'Only a Super Admin can manage webhooks' }, { status: 403 });
  }
  const { path: segments } = await context.params;
  const path = (segments || []).join('/');
  for (const rule of RULES) {
    const m = path.match(rule.re);
    if (!m) continue;
    if (!rule.methods.includes(req.method)) {
      return NextResponse.json({ error: `${req.method} not allowed on ${path || '/'}` }, { status: 405 });
    }
    return forwardToGateway(req, rule.upstream(m), 60000, { 'X-Actor': auth.user.email });
  }
  return NextResponse.json({ error: 'Unknown webhooks route' }, { status: 404 });
}

export const GET = handle;
export const POST = handle;
export const DELETE = handle;
