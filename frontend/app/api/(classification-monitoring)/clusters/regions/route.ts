import { NextRequest, NextResponse } from 'next/server';
import { verifyJWT } from '../../../../lib/jwt';
import { hasModule, normalizeRole } from '../../../../lib/access';
import { gatewayBaseUrl, gatewayHeaders } from '../../../../lib/pipelineProxy';
import { farmScopeHeaders } from '../../../../lib/ownerScope';
import { aggregateRegions, type FarmerLike, type ParcelLike } from '../../../../lib/regionCompare';
import { GET as listCreditFarmers } from '../../../(credit-assessment)/farms/route';

/**
 * GET /api/clusters/regions?state=&district=&crop=
 *
 * Region totals one level below the scope (states → districts → villages):
 *   farm    Farm Monitoring parcels of this tenant (health, risk windows, stage)
 *   credit  credit farmers of this login, only for roles with Credit Assessment
 * Only totals leave: no farm, farmer or plot rows.
 */
export async function GET(req: NextRequest) {
  const token = req.cookies.get('auth-token')?.value;
  const payload = token ? await verifyJWT(token) : null;
  if (!payload?.email) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  const role = normalizeRole((payload as { role?: string }).role);

  const q = req.nextUrl.searchParams;
  const state = q.get('state') || null;
  const district = q.get('district') || null;
  const crop = q.get('crop') || null;

  const sources: Record<string, { available: boolean; error?: string }> = {};

  let parcels: ParcelLike[] | null = null;
  const base = gatewayBaseUrl();
  if (!base) {
    sources.farm = { available: false, error: 'Farm Monitoring backend not configured' };
  } else {
    try {
      const res = await fetch(`${base}/v1/parcels?summary=true`, {
        headers: gatewayHeaders(farmScopeHeaders(payload)),
        signal: AbortSignal.timeout(90000),
        cache: 'no-store',
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error((body as { detail?: string }).detail || `gateway ${res.status}`);
      parcels = Array.isArray((body as { parcels?: unknown }).parcels) ? (body as { parcels: ParcelLike[] }).parcels : [];
      sources.farm = { available: true };
    } catch (e) {
      sources.farm = { available: false, error: e instanceof Error ? e.message : 'Farm data unavailable' };
    }
  }

  let farmers: FarmerLike[] | null = null;
  if (hasModule(role, 'credit')) {
    try {
      // Same owner-scoped list the credit portfolio uses, so the two always agree.
      const res = await listCreditFarmers(req);
      const body = await res.json();
      if (!res.ok) throw new Error(body.error || 'Credit data unavailable');
      farmers = Array.isArray(body.farmers) ? body.farmers : [];
      sources.credit = { available: true };
    } catch (e) {
      sources.credit = { available: false, error: e instanceof Error ? e.message : 'Credit data unavailable' };
    }
  }

  const today = new Date().toISOString().slice(0, 10);
  const out = aggregateRegions({ parcels, farmers, state, district, crop, today });
  return NextResponse.json({ ...out, sources, scope: { state, district, crop }, as_of: today });
}
