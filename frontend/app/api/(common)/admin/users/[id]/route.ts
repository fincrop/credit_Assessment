import { NextRequest, NextResponse } from 'next/server';
import { ObjectId } from 'mongodb';
import bcrypt from 'bcryptjs';
import { cleanText, dbs, moveUserRecords, requireSuperAdmin, type MoveReport } from '../../../../../lib/adminOrgs';
import { ASSIGNABLE_ROLES } from '../../../../../lib/access';
import { ORGS } from '../../../../../lib/sessionUser';

/**
 * PATCH { name?, role?, org_id? (null: no organisation), org_role?, active?, password? }
 *
 * Moving a login to another organisation also re-stamps everything it created
 * (farmers, farm records, jobs, Farm Monitoring farms), so the new organisation's
 * head sees it. Changes apply at the user's next sign-in. Super Admin only; an
 * admin cannot disable or demote their own login (no lock-out).
 */
export async function PATCH(req: NextRequest, context: { params: Promise<{ id: string }> }) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const { id } = await context.params;
  if (!ObjectId.isValid(id)) return NextResponse.json({ error: 'Unknown user' }, { status: 404 });
  const body = await req.json().catch(() => ({}));
  const { auth: adb, data } = await dbs();
  const user = await adb.collection('users').findOne({ _id: new ObjectId(id) });
  if (!user) return NextResponse.json({ error: 'Unknown user' }, { status: 404 });
  const isMe = id === auth.admin.id;

  const set: Record<string, unknown> = { updatedAt: new Date() };
  if (body.name !== undefined) {
    const name = cleanText(body.name);
    if (name.length < 2) return NextResponse.json({ error: 'Name is required' }, { status: 400 });
    set.name = name;
  }
  if (body.role !== undefined) {
    const role = String(body.role);
    if (!ASSIGNABLE_ROLES.includes(role as (typeof ASSIGNABLE_ROLES)[number])) {
      return NextResponse.json({ error: 'Choose a role' }, { status: 400 });
    }
    if (isMe && role !== 'super_admin') {
      return NextResponse.json({ error: 'You cannot remove your own Super Admin role' }, { status: 400 });
    }
    set.role = role;
  }
  if (body.active !== undefined) {
    if (isMe && !body.active) return NextResponse.json({ error: 'You cannot disable your own login' }, { status: 400 });
    set.active = Boolean(body.active);
  }
  if (body.password !== undefined) {
    const pw = typeof body.password === 'string' ? body.password.slice(0, 128) : '';
    if (pw.length < 8) return NextResponse.json({ error: 'Password must be at least 8 characters' }, { status: 400 });
    set.password = await bcrypt.hash(pw, 12);
  }

  let move: MoveReport | null = null;
  const oldOrg = typeof user.org_id === 'string' ? user.org_id : null;
  if (body.org_id !== undefined) {
    const orgId = body.org_id ? String(body.org_id) : null;
    if (orgId && (!ObjectId.isValid(orgId) || !(await adb.collection(ORGS).findOne({ _id: new ObjectId(orgId) })))) {
      return NextResponse.json({ error: 'Unknown organisation' }, { status: 400 });
    }
    set.org_id = orgId;
    if (!orgId) set.org_role = null;
    if (orgId !== oldOrg) {
      move = await moveUserRecords(data, { id, email: String(user.email) }, orgId);
    }
  }
  if (body.org_role !== undefined && (set.org_id ?? oldOrg)) {
    set.org_role = body.org_role === 'head' ? 'head' : 'member';
  }

  await adb.collection('users').updateOne({ _id: user._id }, { $set: set });
  return NextResponse.json({ ok: true, moved: move, applies: 'at the user’s next sign-in' });
}
