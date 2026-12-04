/**
 * Indian cropping seasons for the console's season picker.
 *
 * Windows are the broad national ones (kharif Jun–Nov, rabi Nov–Mar,
 * zaid Mar–Jun). They label and filter console views only; crop science
 * reads its own calendars from the knowledge packs.
 */

export type SeasonKind = 'kharif' | 'rabi' | 'zaid';

export type Season = {
  id: string; // e.g. 'rabi-2026'
  kind: SeasonKind;
  year: number; // the year the season starts in
  label: string; // 'Rabi 2026–27'
  start: string; // ISO date, inclusive
  end: string; // ISO date, inclusive
};

function make(kind: SeasonKind, year: number): Season {
  const yy = String((year + 1) % 100).padStart(2, '0');
  switch (kind) {
    case 'kharif':
      return { id: `kharif-${year}`, kind, year, label: `Kharif ${year}`, start: `${year}-06-01`, end: `${year}-11-30` };
    case 'rabi':
      return { id: `rabi-${year}`, kind, year, label: `Rabi ${year}–${yy}`, start: `${year}-11-01`, end: `${year + 1}-03-31` };
    case 'zaid':
      return { id: `zaid-${year}`, kind, year, label: `Zaid ${year}`, start: `${year}-03-01`, end: `${year}-06-30` };
  }
}

/** The season a date falls in. Overlaps resolve to the season that has just started. */
export function seasonFor(date: Date): Season {
  const m = date.getMonth() + 1;
  const y = date.getFullYear();
  if (m >= 11) return make('rabi', y);
  if (m <= 2) return make('rabi', y - 1);
  if (m <= 5) return make('zaid', y);
  return make('kharif', y);
}

/** Current season first, then the previous ones, newest to oldest. */
export function recentSeasons(today: Date = new Date(), count = 6): Season[] {
  const order: SeasonKind[] = ['zaid', 'kharif', 'rabi'];
  const out: Season[] = [];
  let s = seasonFor(today);
  while (out.length < count) {
    out.push(s);
    const i = order.indexOf(s.kind);
    s = i === 0 ? make('rabi', s.year - 1) : make(order[i - 1], s.year);
  }
  return out;
}

export function parseSeason(id: string | null | undefined): Season | null {
  if (id === ALL_SEASONS.id) return ALL_SEASONS;
  const m = /^(kharif|rabi|zaid)-(\d{4})$/.exec(String(id || ''));
  return m ? make(m[1] as SeasonKind, Number(m[2])) : null;
}

/** "Every season": the picker's first choice; filters nothing. */
export const ALL_SEASONS: Season = {
  id: 'all', kind: 'kharif', year: 0, label: 'All seasons', start: '0000-01-01', end: '9999-12-31',
};

/**
 * The season id a farm belongs to: the season the pipeline monitored it in
 * (`summary.season` / `season_year`), else the season of its declared sowing date.
 */
export function seasonIdOf(farm: {
  declared_sowing?: string | null;
  summary?: { season?: string | null; season_year?: number | null } | null;
}): string | null {
  const s = farm.summary;
  if (s?.season && s.season_year && /^(kharif|rabi|zaid)$/.test(s.season)) return `${s.season}-${s.season_year}`;
  if (farm.declared_sowing) {
    const d = new Date(`${farm.declared_sowing.slice(0, 10)}T00:00:00`);
    if (!Number.isNaN(d.getTime())) return seasonFor(d).id;
  }
  return null;
}

/** Farms per season id. */
export function countBySeason<T>(items: T[], idOf: (item: T) => string | null): Record<string, number> {
  const out: Record<string, number> = {};
  for (const it of items) {
    const id = idOf(it);
    if (id) out[id] = (out[id] || 0) + 1;
  }
  return out;
}

/**
 * The picker's options: "All seasons", then every season that has farms plus the
 * recent ones, newest first.
 */
export function seasonOptions(counts: Record<string, number> | null, today: Date = new Date()): Season[] {
  const byId = new Map<string, Season>();
  for (const s of recentSeasons(today, 4)) byId.set(s.id, s);
  for (const id of Object.keys(counts || {})) {
    const s = parseSeason(id);
    if (s && s.id !== ALL_SEASONS.id) byId.set(s.id, s);
  }
  const list = [...byId.values()].sort((a, b) => (a.start < b.start ? 1 : a.start > b.start ? -1 : 0));
  return [ALL_SEASONS, ...list];
}
