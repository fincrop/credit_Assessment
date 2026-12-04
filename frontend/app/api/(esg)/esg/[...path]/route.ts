import { NextRequest, NextResponse } from 'next/server';
import { forwardToGateway, requireConsoleUser } from '../../../../lib/pipelineProxy';
import { farmScopeHeaders } from '../../../../lib/ownerScope';

/**
 * ESG & Carbon proxy: /api/esg/<path> -> gateway /v1/esg/<path>.
 *
 *   frameworks, frameworks/<id>                 GET checklists
 *   projects                                    GET list, POST create
 *   projects/<id>                               GET detail, PATCH update
 *   projects/<id>/boundary                      DELETE remove the project area
 *   projects/<id>/boundary/from-farms           POST project area = union of its farms
 *   projects/<id>/boundary.geojson              GET project area and farms (GeoJSON)
 *   projects/<id>/checks                        POST run a framework's checks
 *   projects/<id>/evidence                      GET list, POST record evidence
 *   projects/<id>/requirements/<req>            PATCH the team's status for a requirement
 *   projects/<id>/pack?framework=&format=       GET evidence pack (json | csv | geojson)
 *   runs/<run_id>                               GET check-run progress
 *   evidence/<id>                               PATCH review status
 *   calc/vm0051 | calc/vm0047-benchmark         POST indicative calculators (never credits)
 *
 * The caller's organisation scope travels as headers the browser cannot set; anything
 * else is refused.
 */
const ID = '[A-Za-z0-9_-]{3,80}';
const RULES: Array<{ re: RegExp; methods: string[] }> = [
  { re: /^frameworks$/, methods: ['GET'] },
  { re: new RegExp(`^frameworks/${ID}$`), methods: ['GET'] },
  { re: /^projects$/, methods: ['GET', 'POST'] },
  { re: new RegExp(`^projects/${ID}$`), methods: ['GET', 'PATCH'] },
  { re: new RegExp(`^projects/${ID}/boundary$`), methods: ['DELETE'] },
  { re: new RegExp(`^projects/${ID}/boundary/from-farms$`), methods: ['POST'] },
  { re: new RegExp(`^projects/${ID}/boundary\\.geojson$`), methods: ['GET'] },
  { re: new RegExp(`^projects/${ID}/checks$`), methods: ['POST'] },
  { re: new RegExp(`^projects/${ID}/evidence$`), methods: ['GET', 'POST'] },
  { re: new RegExp(`^projects/${ID}/requirements/${ID}$`), methods: ['PATCH'] },
  { re: new RegExp(`^projects/${ID}/pack$`), methods: ['GET'] },
  { re: new RegExp(`^runs/${ID}$`), methods: ['GET'] },
  { re: new RegExp(`^evidence/${ID}$`), methods: ['PATCH'] },
  { re: /^calc\/(vm0051|vm0047-benchmark)$/, methods: ['POST'] },
];

async function handle(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const auth = await requireConsoleUser(req);
  if ('response' in auth) return auth.response;
  const { path: segments } = await context.params;
  const path = (segments || []).join('/');
  const rule = RULES.find((r) => r.re.test(path));
  if (!rule) return NextResponse.json({ error: 'Unknown ESG route' }, { status: 404 });
  if (!rule.methods.includes(req.method)) {
    return NextResponse.json({ error: `${req.method} not allowed on ${path}` }, { status: 405 });
  }
  return forwardToGateway(req, `/v1/esg/${path}`, 120000, farmScopeHeaders(auth.user));
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
export const DELETE = handle;
