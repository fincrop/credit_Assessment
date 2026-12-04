import { NextRequest, NextResponse } from 'next/server';
import { ObjectId } from 'mongodb';
import { cleanText, dbs, requireSuperAdmin } from '../../../../../lib/adminOrgs';
import { ORGS, ORG_KIND_LABELS } from '../../../../../lib/sessionUser';

/** PATCH { name?, kind?, active? }: rename, retype, or pause / resume an organisation. Super Admin only. */
export async function PATCH(req: NextRequest, context: { params: Promise<{ id: string }> }) {
  const auth = await requireSuperAdmin(req);
  if ('response' in auth) return auth.response;
  const { id } = await context.params;
  if (!ObjectId.isValid(id)) return NextResponse.json({ error: 'Unknown organisation' }, { status: 404 });
  const body = await req.json().catch(() => ({}));
  const set: Record<string, unknown> = { updated_at: new Date() };
  if (body.name !== undefined) {
    const name = cleanText(body.name);
    if (name.length < 2) return NextResponse.json({ error: 'Give the organisation a name' }, { status: 400 });
    set.name = name;
  }
  if (body.kind !== undefined) {
    if (!(String(body.kind) in ORG_KIND_LABELS)) return NextResponse.json({ error: 'Unknown organisation type' }, { status: 400 });
    set.kind = String(body.kind);
  }
  if (body.active !== undefined) set.active = Boolean(body.active);
  const { auth: adb } = await dbs();
  const r = await adb.collection(ORGS).updateOne({ _id: new ObjectId(id) }, { $set: set });
  if (!r.matchedCount) return NextResponse.json({ error: 'Unknown organisation' }, { status: 404 });
  return NextResponse.json({ ok: true });
}
