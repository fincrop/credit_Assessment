/**
 * Shared helpers for the crop-classification job routes.
 *
 * Jobs live in their own `classification_jobs` collection rather than the
 * `jobs` collection the credit assessment uses. The two have different stage
 * vocabularies, different payload shapes and different ownership rules (a
 * classification job is owned by whoever drew the area; an assessment job is
 * owned through the farmer record), and merging them would mean every reader
 * of either had to branch on a discriminator.
 */

import { NextRequest, NextResponse } from 'next/server';
import { connectToDatabase } from '../../../../lib/mongodb';
import { canSeeRecord, jobOwnerFilter } from '../../../../lib/ownerScope';
import { verifyJWT } from '../../../../lib/jwt';

export const TARGET_DB =
  process.env.MONGODB_DATABASE || process.env.MONGODB_DB || 'agristack';

export const JOBS_COLLECTION = 'classification_jobs';

export interface AuthedUser {
  id: string;
  email: string;
  role?: string;
  org_id?: string | null;
  org_role?: 'head' | 'member' | null;
}

/** Resolve the caller, or the 401 to return. Never both. */
export async function requireUser(
  req: NextRequest
): Promise<{ user: AuthedUser } | { response: NextResponse }> {
  const token = req.cookies.get('auth-token')?.value;
  if (!token) {
    return { response: NextResponse.json({ error: 'Unauthorized' }, { status: 401 }) };
  }
  const payload = await verifyJWT(token);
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

export async function jobsCollection() {
  const { client } = await connectToDatabase();
  return client.db(TARGET_DB).collection(JOBS_COLLECTION);
}

/** Base URL of the FastAPI service, or null when it is not configured. */
export function pipelineBaseUrl(): string | null {
  const raw = (process.env.PIPELINE_API_URL || process.env.ASSESSMENT_API_URL || '').trim();
  return raw ? raw.replace(/\/$/, '') : null;
}

export function pipelineHeaders(): Record<string, string> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const key = (process.env.PIPELINE_API_SERVICE_KEY || process.env.API_SERVICE_KEY || '').trim();
  if (key) headers['X-API-Key'] = key;
  return headers;
}

/**
 * A classification or monitoring job is visible to the account that created it,
 * its organisation head, and Super Admin (the shared rule in lib/ownerScope).
 */
export function ownedBy(job: Record<string, unknown>, user: AuthedUser): boolean {
  return canSeeRecord(user, job);
}

/** Mongo filter matching `ownedBy`. Used for list queries. */
export function ownedByFilter(user: AuthedUser): Record<string, unknown> {
  return jobOwnerFilter(user);
}

export function typedRegionName(inputs: unknown): string {
  if (!inputs || typeof inputs !== 'object') return '';
  const n = (inputs as Record<string, unknown>).region_name;
  return typeof n === 'string' ? n.trim() : '';
}

/** The typed region name wins over the drawn-polygon default ("Drawn area 1"). */
export function withTypedRegionName<T extends Record<string, unknown>>(
  result: T,
  inputs: unknown
): T {
  const name = typedRegionName(inputs);
  if (!name) return result;
  return { ...result, aoi_name: name };
}

export function areasWithRegionName<T extends { name?: string }>(
  areas: T[],
  inputs: unknown
): T[] {
  const name = typedRegionName(inputs);
  if (!name) return areas;
  return areas.map((a) => ({ ...a, name }));
}
