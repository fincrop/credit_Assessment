/**
 * Cluster catalogue, read from data rather than code.
 *
 * Circles (revenue circles or any other unit a village is tagged with through `inputs.rc_id`)
 * come from the `cluster_catalog` collection when a project has described them there, and
 * otherwise from the classification jobs themselves. Circles that grow the same crop in the
 * same district form a comparison group, unless a circle names its group explicitly.
 */

import { connectToDatabase } from '../../../lib/mongodb';
import { TARGET_DB, jobsCollection, ownedByFilter, type AuthedUser } from '../classification/lib/jobs';

export const CATALOG_COLLECTION = 'cluster_catalog';

export interface Circle {
  id: string;
  name: string;
  district: string;
  state?: string | null;
  taluka?: string | null;
  /** Display name of the crop, e.g. "Soybean". */
  crop: string;
  /** Class name the classifier emits for the crop, e.g. "Soyabean". */
  modelCrop: string;
  /** Every class counted as this crop, e.g. ["Soyabean", "Soyabean+Tur"]. */
  classes: string[];
  villages?: number | null;
  /** Reference (e.g. insured) crop area for the circle. */
  areaHa?: number | null;
  sowing?: string | null;
  group?: string | null;
  note?: string | null;
}

export interface Group {
  id: string;
  district: string;
  crop: string;
  sowing?: string | null;
  note?: string | null;
  rcIds: string[];
}

function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'cluster';
}

function title(s: string): string {
  return s.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export async function loadCatalog(user: AuthedUser): Promise<{ circles: Circle[]; groups: Group[] }> {
  const { client } = await connectToDatabase();
  const rows = await client.db(TARGET_DB).collection(CATALOG_COLLECTION).find({}).toArray();
  const circles = new Map<string, Circle>();
  const groupNotes = new Map<string, Partial<Group>>();
  for (const r of rows) {
    if (r.kind === 'group' && r.id) {
      groupNotes.set(String(r.id), { sowing: r.sowing ?? null, note: r.note ?? null });
      continue;
    }
    if (!r.id) continue;
    const modelCrop = String(r.modelCrop || r.crop || 'Others');
    circles.set(String(r.id), {
      id: String(r.id),
      name: String(r.name || title(String(r.id))),
      district: String(r.district || 'Unassigned'),
      state: r.state ?? null,
      taluka: r.taluka ?? null,
      crop: String(r.crop || modelCrop),
      modelCrop,
      classes: Array.isArray(r.classes) && r.classes.length ? r.classes.map(String) : [modelCrop],
      villages: typeof r.villages === 'number' ? r.villages : null,
      areaHa: typeof r.areaHa === 'number' ? r.areaHa : null,
      sowing: r.sowing ?? null,
      group: r.group ?? null,
      note: r.note ?? null,
    });
  }

  // circles tagged on the caller's jobs but not described in the catalogue
  const jobs = await (await jobsCollection())
    .find({ ...ownedByFilter(user), 'inputs.rc_id': { $type: 'string', $ne: '' } },
      { projection: { inputs: 1 } })
    .toArray();
  for (const j of jobs) {
    const inputs = (j.inputs || {}) as { rc_id?: string; district?: string; state?: string; target_crops?: string[] };
    const id = String(inputs.rc_id || '');
    if (!id || circles.has(id)) continue;
    const crop = (inputs.target_crops && inputs.target_crops[0]) || 'Others';
    circles.set(id, {
      id, name: title(id), district: inputs.district || 'Unassigned', state: inputs.state ?? null,
      crop, modelCrop: crop, classes: [crop],
    });
  }

  const groups = new Map<string, Group>();
  for (const c of circles.values()) {
    const gid = c.group || `${slug(c.district)}-${slug(c.crop)}`;
    const g = groups.get(gid) || {
      id: gid, district: c.district, crop: c.crop, sowing: c.sowing ?? null, note: null, rcIds: [],
      ...groupNotes.get(gid),
    };
    g.rcIds.push(c.id);
    groups.set(gid, g);
  }
  const list = [...groups.values()].sort((a, b) => `${a.district}${a.crop}`.localeCompare(`${b.district}${b.crop}`));
  return { circles: [...circles.values()], groups: list };
}
