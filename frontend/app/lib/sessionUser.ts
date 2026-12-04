/**
 * The signed-in session, built from the `users` record and its organisation.
 *
 * Login is the only place this is read from the database: the result goes into
 * the session token, so a change made in Administration (role, organisation,
 * head / executive, disabled) applies at the user's next sign-in.
 */

import { ObjectId, type Db } from 'mongodb';
import type { JWTPayload } from './jwt';

export const ORGS = 'organisations';

export type OrgKind = 'bank' | 'agribusiness' | 'esg' | 'cluster' | 'other';

export const ORG_KIND_LABELS: Record<OrgKind, string> = {
  bank: 'Bank / NBFC',
  agribusiness: 'Agribusiness',
  esg: 'ESG / Carbon',
  cluster: 'Regional / cluster',
  other: 'Other',
};

export type SessionResult = { ok: true; payload: JWTPayload } | { ok: false; reason: string };

/** Session payload for a user document, or why the user may not sign in. */
export async function sessionFor(db: Db, user: Record<string, unknown>): Promise<SessionResult> {
  if (user.active === false) return { ok: false, reason: 'This account is disabled. Ask your administrator.' };
  let org: Record<string, unknown> | null = null;
  const orgId = typeof user.org_id === 'string' && user.org_id ? user.org_id : null;
  if (orgId && ObjectId.isValid(orgId)) {
    org = await db.collection(ORGS).findOne({ _id: new ObjectId(orgId) });
    if (org && org.active === false) {
      return { ok: false, reason: 'Your organisation’s access is paused. Ask your administrator.' };
    }
  }
  return {
    ok: true,
    payload: {
      id: String(user._id),
      email: String(user.email),
      name: String(user.name || user.email),
      role: String(user.role || ''),
      org_id: org ? orgId : null,
      org_role: org ? (user.org_role === 'head' ? 'head' : 'member') : null,
      org_name: org ? String(org.name || '') : null,
    },
  };
}

/** The user object the browser gets (no password, no internals). */
export function publicUser(p: JWTPayload) {
  return {
    id: p.id,
    email: p.email,
    name: p.name,
    role: p.role,
    org_id: p.org_id ?? null,
    org_role: p.org_role ?? null,
    org_name: p.org_name ?? null,
  };
}
