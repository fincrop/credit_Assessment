import type { JWTPayload } from './jwt';
import { normalizeRole } from './access';

/**
 * WHO SEES WHICH RECORD
 * ─────────────────────
 * One rule for every collection the console reads:
 *   Super Admin              everything (the platform owner)
 *   organisation head        every record of the organisation (org_id)
 *   anyone else              only the records they created themselves
 * A field executive of an organisation is "anyone else": they see what they
 * onboarded, their head sees all of it. Records are stamped with org_id when
 * created (ownerFields) and re-stamped when a user moves organisation.
 *
 * The user comes from the signed session token, so organisation changes apply
 * at the user's next sign-in.
 */
export type ScopeUser = Pick<JWTPayload, 'id' | 'email'> & Partial<Pick<JWTPayload, 'role' | 'org_id' | 'org_role'>>;

export type Scope = 'all' | 'org' | 'own';

export function scopeOf(user: ScopeUser): Scope {
  if (normalizeRole(user.role) === 'super_admin') return 'all';
  if (user.org_id && user.org_role === 'head') return 'org';
  return 'own';
}

function ownClauses(user: ScopeUser, createdField: string, userField: string): Record<string, unknown> {
  const clauses: Record<string, unknown>[] = [];
  if (user.email) clauses.push({ [createdField]: user.email });
  if (user.id) clauses.push({ [userField]: user.id });
  if (clauses.length === 0) return { [createdField]: '__none__' };
  if (clauses.length === 1) return clauses[0];
  return { $or: clauses };
}

/** Mongo filter for records (farmers, farm_info, assessments) this user may see. */
export function ownerFilter(user: ScopeUser): Record<string, unknown> {
  const scope = scopeOf(user);
  if (scope === 'all') return {};
  if (scope === 'org') return { org_id: user.org_id };
  return ownClauses(user, 'created_by', 'user_id');
}

/** The same rule for job documents, which name their owner `requested_by` / `requested_by_user_id`. */
export function jobOwnerFilter(user: ScopeUser): Record<string, unknown> {
  const scope = scopeOf(user);
  if (scope === 'all') return {};
  if (scope === 'org') return { org_id: user.org_id };
  return ownClauses(user, 'requested_by', 'requested_by_user_id');
}

/** In-memory version of the rule, for a document already loaded (a job by id). */
export function canSeeRecord(
  user: ScopeUser,
  doc: Record<string, unknown> | null | undefined
): boolean {
  if (!doc) return false;
  const scope = scopeOf(user);
  if (scope === 'all') return true;
  if (scope === 'org' && doc.org_id === user.org_id) return true;
  const by = doc.created_by ?? doc.requested_by;
  const byId = doc.user_id ?? doc.requested_by_user_id;
  return (!!user.email && by === user.email) || (!!user.id && byId === user.id);
}

/** Ownership stamped on a new record: who created it and, when they belong to one, their organisation. */
export function ownerFields(user: ScopeUser): {
  created_by: string;
  user_id: string;
  org_id?: string;
} {
  return {
    created_by: user.email || '',
    user_id: user.id || '',
    ...(user.org_id ? { org_id: user.org_id } : {}),
  };
}

/** Headers for the Farm Monitoring gateway: what this login may see there, and who is acting. */
export function farmScopeHeaders(user: ScopeUser): Record<string, string> {
  const h: Record<string, string> = {};
  if (user.email) h['X-Actor'] = user.email;
  if (user.org_id) h['X-Actor-Org'] = user.org_id;
  const scope = scopeOf(user);
  if (scope === 'org') h['X-Scope-Org'] = user.org_id as string;
  if (scope === 'own') {
    if (user.org_id) h['X-Scope-Org'] = user.org_id;
    h['X-Scope-User'] = user.email || '__none__';
  }
  return h;
}

/**
 * Does this dashboard user own this farmer?
 *
 * Lives here rather than in a route because it is an AUTHORIZATION check and
 * every route that reads farmer data must ask the same question. A copy of
 * this logic per route drifts, and the drift is only discovered when one route
 * has been leaking a farmer's record to another lender for a month.
 *
 * A farmer can be reached three ways, so all three are checked:
 *   - `farm_info.farmer_id`               (ingested AgriStack record)
 *   - `farmer_farms.agristack_farmer_id`  (onboarding journey, linked)
 *   - `farmer_farms._id`                  (journey with no AgriStack id yet)
 */
export async function isFarmerOwnedBy(
  farmerId: string,
  user: ScopeUser,
  db: {
    collection: (name: string) => {
      findOne: (
        filter: Record<string, unknown>,
        options?: Record<string, unknown>
      ) => Promise<unknown>;
    };
  }
): Promise<boolean> {
  const id = String(farmerId || '').trim();
  if (!id) return false;
  const ownership = ownerFilter(user);

  const farmInfo = await db
    .collection('farm_info')
    .findOne({ farmer_id: id, ...ownership }, { projection: { _id: 1 } });
  if (farmInfo) return true;

  const journey = await db
    .collection('farmer_farms')
    .findOne({ agristack_farmer_id: id, ...ownership }, { projection: { _id: 1 } });
  if (journey) return true;

  try {
    const { ObjectId } = await import('mongodb');
    if (ObjectId.isValid(id)) {
      const byId = await db
        .collection('farmer_farms')
        .findOne({ _id: new ObjectId(id), ...ownership }, { projection: { _id: 1 } });
      if (byId) return true;
    }
  } catch {
    /* ObjectId construction can throw on malformed input — not ownership. */
  }

  return false;
}
