/** Links and lookups for the Village view (/farm-monitoring/village). */

type Place = { state?: string | null; district?: string | null; taluka?: string | null; village?: string | null };

const KEYS = ['state', 'district', 'taluka', 'village'] as const;

/** The Village view for a place (the baseline is looked up by LGD names). */
export function villageHref(lgd: Place | null | undefined): string {
  const q = new URLSearchParams();
  for (const k of KEYS) {
    const v = lgd?.[k];
    if (v) q.set(k, v);
  }
  return `/farm-monitoring/village?${q.toString()}`;
}

/** The gateway query for the baseline: state, district and village name (taluka is not part of the key). */
export function baselineQuery(place: Place): string {
  const q = new URLSearchParams();
  for (const k of ['state', 'district', 'village'] as const) {
    const v = place[k];
    if (v) q.set(k, v);
  }
  return q.toString();
}
