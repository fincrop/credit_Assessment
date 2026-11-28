/**
 * Regional comparison for Cluster Analysis: the client's farms and farmers
 * rolled up by state → district → village, one level below the current scope.
 *
 * Pure function so it can be tested without Mongo or the gateway. Only totals
 * leave here: no farm, farmer or plot rows.
 */

import { bandForIndex, type KbsBandId } from './kbsScore';

export type RegionLevel = 'state' | 'district' | 'village';

/** The slice of a Farm Monitoring parcel this needs. */
export interface ParcelLike {
  status?: string;
  area_ha?: number | null;
  declared_crop?: string | null;
  declared_harvest?: string | null;
  lgd?: { state?: string; district?: string; taluka?: string; village?: string } | null;
  summary?: {
    monitored?: boolean;
    health?: string | null;
    village_context?: boolean;
    risk_windows_open?: number;
    stage?: string | null;
    das?: number | null;
    last_clear_observation?: string | null;
    harvest_start?: string | null;
    next_pick?: { expected?: string } | null;
  } | null;
}

/** The slice of a credit farmer (GET /api/farms) this needs. */
export interface FarmerLike {
  index_score?: number | null;
  has_assessment?: boolean;
  location?: {
    state?: { name?: string | null } | null;
    district?: { name?: string | null } | null;
    taluka?: { name?: string | null } | null;
    village?: { name?: string | null } | null;
  } | null;
  farms?: Array<{ primary_crop?: string | null; area_ha?: number | null; index_score?: number | null }>;
}

export interface FarmAgg {
  farms: number;
  area_ha: number;
  monitored: number;
  /** Farms with a health score (village-context farms never get one). */
  scored: number;
  health: Record<'healthy' | 'mild' | 'moderate' | 'severe', number>;
  village_context: number;
  risk_open: number;
  /** Farms with at least one open risk window. */
  farms_at_risk: number;
  harvest_30d: number;
  /** Monitored farms with no clear image for more than 15 days. */
  stale: number;
  stages: Record<string, number>;
  das_median: number | null;
}

export interface CreditAgg {
  farmers: number;
  plots: number;
  area_ha: number;
  assessed: number;
  scored: number;
  /** Area-weighted mean of farmer index (0–100). */
  avg_index: number | null;
  bands: Record<KbsBandId, number>;
  /** Scored plots in Fair or Poor. */
  weak_plots: number;
  scored_plots: number;
}

export interface RegionRow {
  key: string;
  name: string;
  /** Taluka or district the region sits in, for display. */
  parent: string | null;
  farm: FarmAgg | null;
  credit: CreditAgg | null;
}

export interface RegionCompare {
  level: RegionLevel;
  regions: RegionRow[];
  total: { farm: FarmAgg | null; credit: CreditAgg | null };
  /** Stages seen, youngest first (ordered by mean days after sowing). */
  stage_order: string[];
  crops: Array<{ name: string; farms: number; plots: number }>;
}

const norm = (s: string | null | undefined) => String(s ?? '').trim().toLowerCase();

function titleCase(s: string): string {
  return s.toLowerCase().replace(/\b[a-z]/g, (c) => c.toUpperCase());
}

function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b.slice(0, 10)) - Date.parse(a.slice(0, 10))) / 86400000);
}

function emptyFarm(): FarmAgg {
  return {
    farms: 0, area_ha: 0, monitored: 0, scored: 0,
    health: { healthy: 0, mild: 0, moderate: 0, severe: 0 },
    village_context: 0, risk_open: 0, farms_at_risk: 0, harvest_30d: 0, stale: 0, stages: {}, das_median: null,
  };
}

function emptyCredit(): CreditAgg {
  return {
    farmers: 0, plots: 0, area_ha: 0, assessed: 0, scored: 0, avg_index: null,
    bands: { poor: 0, fair: 0, good: 0, excellent: 0 }, weak_plots: 0, scored_plots: 0,
  };
}

export function levelFor(state?: string | null, district?: string | null): RegionLevel {
  return district ? 'village' : state ? 'district' : 'state';
}

export function aggregateRegions(opts: {
  parcels: ParcelLike[] | null;
  farmers: FarmerLike[] | null;
  state?: string | null;
  district?: string | null;
  crop?: string | null;
  today: string;
}): RegionCompare {
  const level = levelFor(opts.state, opts.district);
  const wantCrop = norm(opts.crop);
  const rows = new Map<string, RegionRow & { _das: number[]; _w: number; _sum: number }>();
  const stageDas = new Map<string, { sum: number; n: number }>();
  const crops = new Map<string, { name: string; farms: number; plots: number }>();
  const totalFarm = opts.parcels ? emptyFarm() : null;
  const totalCredit = opts.farmers ? emptyCredit() : null;
  const totalDas: number[] = [];
  let tW = 0, tSum = 0;

  const inScope = (s?: string | null, d?: string | null) =>
    (!opts.state || norm(s) === norm(opts.state)) && (!opts.district || norm(d) === norm(opts.district));

  const rowFor = (place: { state?: string | null; district?: string | null; taluka?: string | null; village?: string | null }) => {
    const raw = level === 'state' ? place.state : level === 'district' ? place.district : place.village;
    const name = raw && raw.trim() ? titleCase(raw.trim()) : 'Unknown';
    const parent = level === 'village' ? (place.taluka ? titleCase(place.taluka) : null)
      : level === 'district' ? (place.state ? titleCase(place.state) : null) : null;
    const key = norm(name) || 'unknown';
    let r = rows.get(key);
    if (!r) {
      r = { key, name, parent, farm: opts.parcels ? emptyFarm() : null, credit: opts.farmers ? emptyCredit() : null, _das: [], _w: 0, _sum: 0 };
      rows.set(key, r);
    }
    return r;
  };

  const countCrop = (name: string | null | undefined, kind: 'farms' | 'plots') => {
    if (!name) return;
    const k = norm(name);
    const c = crops.get(k) ?? { name: titleCase(name), farms: 0, plots: 0 };
    c[kind] += 1;
    crops.set(k, c);
  };

  for (const p of opts.parcels ?? []) {
    if (p.status === 'retired') continue;
    const lgd = p.lgd ?? {};
    if (!inScope(lgd.state, lgd.district)) continue;
    countCrop(p.declared_crop, 'farms');
    if (wantCrop && norm(p.declared_crop) !== wantCrop) continue;
    const r = rowFor(lgd);
    for (const f of [r.farm!, totalFarm!]) {
      const s = p.summary;
      f.farms += 1;
      f.area_ha += typeof p.area_ha === 'number' ? p.area_ha : 0;
      if (!s) continue;
      if (s.monitored) f.monitored += 1;
      if (s.village_context) f.village_context += 1;
      else if (s.health && s.health in f.health) {
        f.scored += 1;
        f.health[s.health as keyof FarmAgg['health']] += 1;
      }
      const open = s.risk_windows_open ?? 0;
      f.risk_open += open;
      if (open > 0) f.farms_at_risk += 1;
      const harvest = s.harvest_start ?? s.next_pick?.expected ?? p.declared_harvest ?? null;
      if (harvest) {
        const d = daysBetween(opts.today, harvest);
        if (d >= -7 && d <= 30) f.harvest_30d += 1;
      }
      if (s.monitored && s.last_clear_observation && daysBetween(s.last_clear_observation, opts.today) > 15) f.stale += 1;
      if (s.stage) f.stages[s.stage] = (f.stages[s.stage] ?? 0) + 1;
    }
    const s = p.summary;
    if (s?.das != null) {
      r._das.push(s.das);
      totalDas.push(s.das);
      if (s.stage) {
        const e = stageDas.get(s.stage) ?? { sum: 0, n: 0 };
        e.sum += s.das;
        e.n += 1;
        stageDas.set(s.stage, e);
      }
    }
  }

  for (const f of opts.farmers ?? []) {
    const loc = f.location ?? {};
    const place = { state: loc.state?.name, district: loc.district?.name, taluka: loc.taluka?.name, village: loc.village?.name };
    if (!inScope(place.state, place.district)) continue;
    const plots = (f.farms ?? []);
    plots.forEach((pl) => countCrop(pl.primary_crop, 'plots'));
    const mine = wantCrop ? plots.filter((pl) => norm(pl.primary_crop) === wantCrop) : plots;
    if (wantCrop && !mine.length) continue;
    const r = rowFor(place);
    const area = mine.reduce((s, pl) => s + (typeof pl.area_ha === 'number' ? pl.area_ha : 0), 0);
    // With a crop filter the farmer score is the area-weighted mean of that crop's scored plots.
    const scoredMine = mine.filter((pl) => typeof pl.index_score === 'number');
    const idx = wantCrop
      ? (scoredMine.length
        ? scoredMine.reduce((s, pl) => s + (pl.index_score as number) * ((pl.area_ha ?? 0) || 1), 0)
          / scoredMine.reduce((s, pl) => s + ((pl.area_ha ?? 0) || 1), 0)
        : null)
      : (typeof f.index_score === 'number' ? f.index_score : null);
    for (const c of [r.credit!, totalCredit!]) {
      c.farmers += 1;
      c.plots += mine.length;
      c.area_ha += area;
      if (f.has_assessment) c.assessed += 1;
      if (idx != null) {
        c.scored += 1;
        const b = bandForIndex(idx);
        if (b) c.bands[b.id] += 1;
      }
      for (const pl of scoredMine) {
        c.scored_plots += 1;
        const b = bandForIndex(pl.index_score);
        if (b && (b.id === 'poor' || b.id === 'fair')) c.weak_plots += 1;
      }
    }
    if (idx != null) {
      const w = area || 1;
      r._w += w; r._sum += w * idx;
      tW += w; tSum += w * idx;
    }
  }

  const median = (xs: number[]) => {
    if (!xs.length) return null;
    const s = [...xs].sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : Math.round((s[m - 1] + s[m]) / 2);
  };

  const regions: RegionRow[] = [...rows.values()]
    .map(({ _das, _w, _sum, ...r }) => ({
      ...r,
      farm: r.farm ? { ...r.farm, area_ha: Math.round(r.farm.area_ha * 100) / 100, das_median: median(_das) } : null,
      credit: r.credit ? { ...r.credit, area_ha: Math.round(r.credit.area_ha * 100) / 100, avg_index: _w ? Math.round((_sum / _w) * 10) / 10 : null } : null,
    }))
    .filter((r) => (r.farm?.farms ?? 0) + (r.credit?.farmers ?? 0) > 0)
    .sort((a, b) => ((b.farm?.farms ?? 0) + (b.credit?.farmers ?? 0)) - ((a.farm?.farms ?? 0) + (a.credit?.farmers ?? 0)) || a.name.localeCompare(b.name));

  return {
    level,
    regions,
    total: {
      farm: totalFarm ? { ...totalFarm, area_ha: Math.round(totalFarm.area_ha * 100) / 100, das_median: median(totalDas) } : null,
      credit: totalCredit ? { ...totalCredit, area_ha: Math.round(totalCredit.area_ha * 100) / 100, avg_index: tW ? Math.round((tSum / tW) * 10) / 10 : null } : null,
    },
    stage_order: [...stageDas.entries()].sort((a, b) => a[1].sum / a[1].n - b[1].sum / b[1].n).map(([k]) => k),
    crops: [...crops.values()].sort((a, b) => (b.farms + b.plots) - (a.farms + a.plots)),
  };
}
