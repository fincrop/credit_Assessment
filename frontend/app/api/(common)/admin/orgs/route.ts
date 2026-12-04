import { NextRequest, NextResponse } from 'next/server';
import { cleanText, dbs, requireSuperAdmin } from '../../../../lib/adminOrgs';
import { ORGS, ORG_KIND_LABELS, type OrgKind } from '../../../../lib/sessionUser';

/** GET: every organisation with its people and farmer counts. POST: create one. Super Admin only. */
export async function GET(req: NextRequest) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const { auth: adb, data } = await dbs();
  const orgs = await adb.collection(ORGS).find({}).sort({ name: 1 }).toArray();
  const members = await adb.collection('users').aggregate([
    { $match: { org_id: { $type: 'string' } } },
    { $group: { _id: '$org_id', n: { $sum: 1 }, heads: { $sum: { $cond: [{ $eq: ['$org_role', 'head'] }, 1, 0] } } } },
  ]).toArray();
  const farmers = await data.collection('farmer_farms').aggregate([
    { $match: { org_id: { $type: 'string' } } },
    { $group: { _id: '$org_id', n: { $sum: 1 } } },
  ]).toArray();
  const m = new Map(members.map((r) => [String(r._id), r]));
  const f = new Map(farmers.map((r) => [String(r._id), Number(r.n)]));
  return NextResponse.json({
    organisations: orgs.map((o) => {
      const id = o._id.toString();
      return {
        id,
        name: o.name,
        kind: o.kind ?? 'other',
        active: o.active !== false,
        created_at: o.created_at ?? null,
        members: Number(m.get(id)?.n ?? 0),
        heads: Number(m.get(id)?.heads ?? 0),
        farmers: f.get(id) ?? 0,
      };
    }),
    kinds: ORG_KIND_LABELS,
  });
}

export async function POST(req: NextRequest) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const body = await req.json().catch(() => ({}));
  const name = cleanText(body.name);
  const kind = (cleanText(body.kind, 20) || 'other') as OrgKind;
  if (name.length < 2) return NextResponse.json({ error: 'Give the organisation a name' }, { status: 400 });
  if (!(kind in ORG_KIND_LABELS)) return NextResponse.json({ error: 'Unknown organisation type' }, { status: 400 });
  const { auth: adb } = await dbs();
  const dup = await adb.collection(ORGS).findOne({ name: { $regex: `^${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`, $options: 'i' } });
  if (dup) return NextResponse.json({ error: 'An organisation with this name already exists' }, { status: 409 });
  const now = new Date();
  const r = await adb.collection(ORGS).insertOne({ name, kind, active: true, created_at: now, updated_at: now, created_by: auth.admin.email });
  return NextResponse.json({ id: r.insertedId.toString(), name, kind, active: true }, { status: 201 });
}
