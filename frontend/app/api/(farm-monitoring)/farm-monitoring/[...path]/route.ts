import { NextRequest, NextResponse } from 'next/server';
import { forwardToGateway, requireConsoleUser } from '../../../../lib/pipelineProxy';
import { farmScopeHeaders } from '../../../../lib/ownerScope';

/**
 * Farm Monitoring proxy: /api/farm-monitoring/<path> -> gateway.
 *
 *   parcels                                 GET list, POST register
 *   parcels/<id>                            GET
 *   parcels/<id>/confirm-boundary           POST
 *   parcels/<id>/verify                     POST (slow: land-cover pull)
 *   parcels/<id>/state | timeseries         GET parcel state (WP7)
 *   parcels/<id>/alerts                     GET risk windows (WP8)
 *   parcels/<id>/signals                    GET every published value in the signal envelope (S15)
 *   parcels/<id>/dashboard                  GET the farm page in one call (no pixels)
 *   parcels/<id>/summary|frames|weather     GET the same page in three parts, loaded side by side
 *   villages/baseline?state=&district=&village=  GET village baseline (WP6)
 *   parcels/<id>/rasters                    GET archived GeoTIFFs per timestamp
 *   parcels/<id>/rasters/<raster_id>/file   GET the GeoTIFF
 *   parcels/<id>/rasters/<raster_id>/preview.png  GET the GeoTIFF coloured, clipped to the farm
 *   storage                                 GET which backends are in use
 *   crops                                   GET crops the Knowledge Library knows (with local names)
 *   runs                                    POST start a parcel state update; GET ?parcel_id= latest run
 *   runs/<run_id>                           GET run progress
 *
 * Anything else is refused, so the proxy cannot be used to reach other routes.
 */
const ID = '[A-Za-z0-9_-]{3,80}';
const RULES: Array<{ re: RegExp; methods: string[]; upstream: (m: RegExpMatchArray) => string }> = [
  { re: /^parcels$/, methods: ['GET', 'POST'], upstream: () => '/v1/parcels' },
  { re: new RegExp(`^parcels/(${ID})$`), methods: ['GET', 'PATCH'], upstream: (m) => `/v1/parcels/${m[1]}` },
  {
    re: new RegExp(`^parcels/(${ID})/(confirm-boundary|verify)$`),
    methods: ['POST'],
    upstream: (m) => `/v1/parcels/${m[1]}/${m[2]}`,
  },
  {
    re: new RegExp(`^parcels/(${ID})/(rasters|state|timeseries|alerts|signals|boundary-check|boundary-versions|dashboard|summary|frames|weather)$`),
    methods: ['GET'],
    upstream: (m) => `/v1/parcels/${m[1]}/${m[2]}`,
  },
  {
    re: new RegExp(`^parcels/(${ID})/rasters/(${ID})/(file|preview\\.png|values\\.json)$`),
    methods: ['GET'],
    upstream: (m) => `/v1/parcels/${m[1]}/rasters/${m[2]}/${m[3]}`,
  },
  {
    // S18: a person's answer to a boundary check (the check itself only suggests)
    re: new RegExp(`^parcels/(${ID})/boundary-check/(${ID})/(accept|reject|ask-farmer)$`),
    methods: ['POST'],
    upstream: (m) => `/v1/parcels/${m[1]}/boundary-check/${m[2]}/${m[3]}`,
  },
  { re: /^boundary-reviews$/, methods: ['GET'], upstream: () => '/v1/farm-monitoring/boundary-reviews' },
  { re: /^storage$/, methods: ['GET'], upstream: () => '/v1/farm-monitoring/storage' },
  { re: /^crops$/, methods: ['GET'], upstream: () => '/v1/farm-monitoring/crops' },
  { re: /^runs$/, methods: ['GET', 'POST'], upstream: () => '/v1/farm-monitoring/runs' },
  { re: new RegExp(`^runs/(${ID})$`), methods: ['GET'], upstream: (m) => `/v1/farm-monitoring/runs/${m[1]}` },
  { re: /^villages\/baseline$/, methods: ['GET'], upstream: () => '/v1/villages/baseline' },
];

async function handle(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const auth = await requireConsoleUser(req);
  if ('response' in auth) return auth.response;
  const { path: segments } = await context.params;
  const path = (segments || []).join('/');
  for (const rule of RULES) {
    const m = path.match(rule.re);
    if (!m) continue;
    if (!rule.methods.includes(req.method)) {
      return NextResponse.json({ error: `${req.method} not allowed on ${path}` }, { status: 405 });
    }
    // Land-cover verification pulls three years of imagery: allow it time.
    const timeout = path.endsWith('/verify') || req.nextUrl.searchParams.get('verify') === 'true' ? 600000 : 120000;
    // Who may see which farm (organisation head / field executive) is enforced by the gateway
    // from these headers; the browser can never set them.
    return forwardToGateway(req, rule.upstream(m), timeout, farmScopeHeaders(auth.user));
  }
  return NextResponse.json({ error: 'Unknown Farm Monitoring route' }, { status: 404 });
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
