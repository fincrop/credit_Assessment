/**
 * Administration › Organisations & users: server helpers.
 *
 * Super Admin only (proxy.ts guards /api/admin by the `admin` module, and every
 * route checks again with requireSuperAdmin). Users and organisations live in the
 * console's Mongo database; Farm Monitoring parcels live behind the gateway and
 * are moved with POST /v1/parcels/assign-org.
 */

import { NextRequest, NextResponse } from 'next/server';
import type { Db } from 'mongodb';
import { connectToDatabase } from './mongodb';
import { verifyJWT, type JWTPayload } from './jwt';
import { normalizeRole } from './access';
import { gatewayBaseUrl, gatewayHeaders } from './pipelineProxy';

const DATA_DB = process.env.MONGODB_DATABASE || process.env.MONGODB_DB || 'agristack';

export async function requireSuperAdmin(req: NextRequest): Promise<{ admin: JWTPayload } | { response: NextResponse }> {
  const token = req.cookies.get('auth-token')?.value;
  const payload = token ? await verifyJWT(token) : null;
  if (!payload?.email) return { response: NextResponse.json({ error: 'Unauthorized' }, { status: 401 }) };
  if (normalizeRole(payload.role) !== 'super_admin') {
    return { response: NextResponse.json({ error: 'Only a Super Admin can manage organisations' }, { status: 403 }) };
  }
  return { admin: payload };
}

/** The console's databases: `users` / `organisations` and the data collections. */
export async function dbs(): Promise<{ auth: Db; data: Db }> {
  const { client, db } = await connectToDatabase();
  return { auth: db, data: client.db(DATA_DB) };
}

/** Collections whose records carry `created_by` / `user_id`, and the job collections (`requested_by`). */
const OWNED = ['farmer_farms', 'farm_info'];
const JOBS = ['jobs', 'classification_jobs', 'monitoring_jobs'];

export interface MoveReport {
  records: number;
  jobs: number;
  farms: number | null;
  farms_error?: string;
}

/**
 * Re-stamp everything a login created with its (new) organisation, so the head of
 * that organisation sees it. `orgId` null takes the records out of any organisation.
 */
export async function moveUserRecords(data: Db, user: { id: string; email: string }, orgId: string | null): Promise<MoveReport> {
  const set = orgId ? { $set: { org_id: orgId } } : { $unset: { org_id: '' } };
  let records = 0;
  for (const name of OWNED) {
    const r = await data.collection(name).updateMany({ $or: [{ created_by: user.email }, { user_id: user.id }] }, set);
    records += r.modifiedCount;
  }
  let jobs = 0;
  for (const name of JOBS) {
    const r = await data.collection(name).updateMany(
      { $or: [{ requested_by: user.email }, { requested_by_user_id: user.id }] }, set);
    jobs += r.modifiedCount;
  }
  const out: MoveReport = { records, jobs, farms: null };
  const base = gatewayBaseUrl();
  if (!base) {
    out.farms_error = 'Farm Monitoring backend not configured';
    return out;
  }
  try {
    const res = await fetch(`${base}/v1/parcels/assign-org`, {
      method: 'POST',
      headers: gatewayHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ registered_by: user.email, org_id: orgId }),
      signal: AbortSignal.timeout(60000),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error((body as { detail?: string }).detail || `gateway ${res.status}`);
    out.farms = Number((body as { moved?: number }).moved ?? 0);
  } catch (e) {
    out.farms_error = e instanceof Error ? e.message : 'Could not move the Farm Monitoring farms';
  }
  return out;
}

export function cleanText(v: unknown, max = 120): string {
  return typeof v === 'string' ? v.trim().slice(0, max) : '';
}
