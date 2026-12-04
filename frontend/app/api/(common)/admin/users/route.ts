import { NextRequest, NextResponse } from 'next/server';
import { ObjectId } from 'mongodb';
import bcrypt from 'bcryptjs';
import { cleanText, dbs, requireSuperAdmin } from '../../../../lib/adminOrgs';
import { ASSIGNABLE_ROLES, normalizeRole } from '../../../../lib/access';
import { ORGS } from '../../../../lib/sessionUser';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** GET: every login with its role, organisation and how many farmers it onboarded. Super Admin only. */
export async function GET(req: NextRequest) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const { auth: adb, data } = await dbs();
  const users = await adb.collection('users')
    .find({}, { projection: { password: 0 } })
    .sort({ createdAt: -1 })
    .toArray();
  const counts = await data.collection('farmer_farms').aggregate([
    { $group: { _id: '$created_by', n: { $sum: 1 } } },
  ]).toArray();
  const byEmail = new Map(counts.map((r) => [String(r._id), Number(r.n)]));
  return NextResponse.json({
    users: users.map((u) => ({
      id: u._id.toString(),
      name: u.name ?? '',
      email: u.email,
      role: u.role ?? '',
      role_effective: normalizeRole(u.role),
      // 'user' / empty: accounts made before roles existed, which still map to Super Admin.
      legacy_role: !u.role || u.role === 'user',
      org_id: typeof u.org_id === 'string' ? u.org_id : null,
      org_role: u.org_role === 'head' ? 'head' : u.org_id ? 'member' : null,
      active: u.active !== false,
      created_at: u.createdAt ?? null,
      farmers: byEmail.get(String(u.email)) ?? 0,
      is_me: String(u._id) === auth.admin.id,
    })),
  });
}

/** POST { name, email, password, role, org_id?, org_role? }: create a login. Super Admin only. */
export async function POST(req: NextRequest) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const body = await req.json().catch(() => ({}));
  const name = cleanText(body.name);
  const email = cleanText(body.email, 254).toLowerCase();
  const password = typeof body.password === 'string' ? body.password.slice(0, 128) : '';
  const role = String(body.role || '');
  const orgId = body.org_id ? String(body.org_id) : null;
  const orgRole = body.org_role === 'head' ? 'head' : 'member';
  if (name.length < 2) return NextResponse.json({ error: 'Name is required' }, { status: 400 });
  if (!EMAIL_RE.test(email)) return NextResponse.json({ error: 'A valid email is required' }, { status: 400 });
  if (password.length < 8) return NextResponse.json({ error: 'Password must be at least 8 characters' }, { status: 400 });
  if (!ASSIGNABLE_ROLES.includes(role as (typeof ASSIGNABLE_ROLES)[number])) {
    return NextResponse.json({ error: 'Choose a role' }, { status: 400 });
  }
  const { auth: adb } = await dbs();
  if (orgId && (!ObjectId.isValid(orgId) || !(await adb.collection(ORGS).findOne({ _id: new ObjectId(orgId) })))) {
    return NextResponse.json({ error: 'Unknown organisation' }, { status: 400 });
  }
  if (await adb.collection('users').findOne({ email })) {
    return NextResponse.json({ error: 'A login with this email already exists' }, { status: 409 });
  }
  const now = new Date();
  const r = await adb.collection('users').insertOne({
    name, email, password: await bcrypt.hash(password, 12), role,
    org_id: orgId, org_role: orgId ? orgRole : null, active: true,
    createdAt: now, updatedAt: now, created_by_admin: auth.admin.email,
  });
  return NextResponse.json({ id: r.insertedId.toString() }, { status: 201 });
}
