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
  const m = /^(kharif|rabi|zaid)-(\d{4})$/.exec(String(id || ''));
  return m ? make(m[1] as SeasonKind, Number(m[2])) : null;
}
