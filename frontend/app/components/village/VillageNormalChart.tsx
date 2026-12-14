'use client';

/**
 * The village's season against its own past seasons (WP6 village normal).
 *
 * Shared by Farm Monitoring (Village view, parcel page) and Classification &
 * Monitoring (job results): the backend writes the same `village_condition`
 * block in both (raster engine `village_normal.compute`).
 *
 * x = days from that year's monsoon onset, so an early or late monsoon is not
 * read as a good or bad crop. The normal is a neutral reference (grey band
 * P25-P75 + dashed median), this season is the one coloured line. Village-level
 * only: never a parcel claim.
 */

import { useMemo, useState } from 'react';

export interface VillageCondition {
  status?: string | null;
  reason?: string | null;
  note?: string | null;
  offsets_days?: number[];
  current?: Array<number | null>;
  normal_median?: Array<number | null>;
  normal_p25?: Array<number | null>;
  normal_p75?: Array<number | null>;
  years?: number[] | string[];
  onsets?: Record<string, string | null>;
  longest_below_p25_bins?: number;
  /** Rabi (S4): each season aligned on its sowing-window start instead of monsoon onset. */
  alignment?: 'sowing_window' | string;
  anchor?: string | null;
}

const STATUS: Record<string, { label: string; tone: string; text: string }> = {
  near_normal: { label: 'Near normal', tone: 'bg-ok-bg text-ok', text: 'The village cropland is greening like its usual season.' },
  below_normal: {
    label: 'Below normal', tone: 'bg-warn-bg text-warn',
    text: 'The village cropland has stayed below its usual range (below the 25th percentile) for 20 days or more.',
  },
  unavailable: { label: 'Not available', tone: 'bg-rule-soft text-ink-2', text: 'Too few past seasons or images to build a normal.' },
};

export function villageConditionLabel(status?: string | null): { label: string; tone: string; text: string } {
  return STATUS[status ?? 'unavailable'] ?? { label: status ? status.replace(/_/g, ' ') : 'Not available', tone: 'bg-rule-soft text-ink-2', text: '' };
}

export function VillageConditionChip({ status }: { status?: string | null }) {
  const s = villageConditionLabel(status);
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-semibold ${s.tone}`} title={s.text}>
      {status === 'below_normal' ? '▼' : status === 'near_normal' ? '●' : '○'} {s.label}
    </span>
  );
}

// Console text inks and one series colour (charts.tsx SERIES[0]); the normal is neutral by design.
const CURRENT = '#2F6FDE';
const NORMAL = '#6B7A74';
const BAND = '#E4E9E6';
const AXIS = '#5F6F68';
const GRID = '#E1E6E3';
const W = 640;
const H = 220;
const PAD = { l: 40, r: 14, t: 14, b: 30 };

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export function VillageNormalChart({ condition, onsetDate, compact = false }: {
  condition: VillageCondition | null | undefined;
  onsetDate?: string | null;
  compact?: boolean;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);

  const rows = useMemo(() => {
    const xs = condition?.offsets_days ?? [];
    return xs.map((x, i) => ({
      x,
      cur: num(condition?.current?.[i]),
      med: num(condition?.normal_median?.[i]),
      p25: num(condition?.normal_p25?.[i]),
      p75: num(condition?.normal_p75?.[i]),
    }));
  }, [condition]);

  const status = condition?.status ?? 'unavailable';
  const s = villageConditionLabel(status);
  const years = (condition?.years ?? []).map(String);
  const hasNormal = rows.some((r) => r.med != null);
  const rabi = condition?.alignment === 'sowing_window';
  const zero = rabi ? 'window start' : 'onset';
  const fromZero = rabi ? 'days from the sowing-window start' : 'days from onset';

  if (!condition) {
    return <p className="text-[13px] text-ink-muted">No village comparison in this run.</p>;
  }

  const header = (
    <div className="flex flex-wrap items-center gap-2">
      <VillageConditionChip status={status} />
      <span className="text-[12.5px] text-ink-2">
        {s.text}
        {status === 'unavailable' && condition.reason ? ` (${condition.reason})` : ''}
      </span>
    </div>
  );

  if (!hasNormal) return header;

  const xs = rows.map((r) => r.x);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  const vals = rows.flatMap((r) => [r.cur, r.p25, r.p75, r.med]).filter((v): v is number => v != null);
  const y0 = Math.max(0, Math.floor((Math.min(...vals) - 0.05) * 10) / 10);
  const y1 = Math.min(1, Math.ceil((Math.max(...vals) + 0.05) * 10) / 10);
  const h = compact ? 170 : H;
  const px = (x: number) => PAD.l + ((x - x0) / Math.max(1, x1 - x0)) * (W - PAD.l - PAD.r);
  const py = (y: number) => PAD.t + (1 - (y - y0) / Math.max(1e-6, y1 - y0)) * (h - PAD.t - PAD.b);

  const path = (key: 'cur' | 'med') => {
    let d = '';
    let pen = false;
    for (const r of rows) {
      const v = r[key];
      if (v == null) { pen = false; continue; }
      d += `${pen ? 'L' : 'M'}${px(r.x).toFixed(1)},${py(v).toFixed(1)}`;
      pen = true;
    }
    return d;
  };
  const band = (() => {
    const ok = rows.filter((r) => r.p25 != null && r.p75 != null);
    if (ok.length < 2) return '';
    const top = ok.map((r) => `${px(r.x).toFixed(1)},${py(r.p75!).toFixed(1)}`);
    const bot = [...ok].reverse().map((r) => `${px(r.x).toFixed(1)},${py(r.p25!).toFixed(1)}`);
    return `M${top.join('L')}L${bot.join('L')}Z`;
  })();
  const yTicks = Array.from({ length: Math.round((y1 - y0) / 0.1) + 1 }, (_, i) => +(y0 + i * 0.1).toFixed(1))
    .filter((_, i, a) => a.length <= 6 || i % 2 === 0);
  const xTicks = xs.filter((x) => x % 30 === 0);
  const hv = hover != null ? rows[hover] : null;

  return (
    <div className="flex flex-col gap-2">
      {header}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <ul className="flex flex-wrap items-center gap-3 text-[12px] text-ink-2" aria-label="Legend">
          <li className="flex items-center gap-1.5"><span className="inline-block h-[2px] w-5" style={{ background: CURRENT }} />This season</li>
          <li className="flex items-center gap-1.5">
            <span className="inline-block h-[2px] w-5 border-t-2 border-dashed" style={{ borderColor: NORMAL }} />
            Normal (median{years.length ? `, ${years[0]}–${years[years.length - 1]}` : ''})
          </li>
          <li className="flex items-center gap-1.5"><span className="inline-block h-3 w-5 rounded-sm" style={{ background: BAND }} />Usual range (P25–P75)</li>
        </ul>
        <div role="tablist" aria-label="Show as" className="flex rounded-[8px] border border-rule bg-paper-raised p-[2px] text-[12px]">
          {(['Chart', 'Table'] as const).map((k) => (
            <button key={k} type="button" role="tab" aria-selected={(k === 'Table') === asTable}
                    onClick={() => setAsTable(k === 'Table')}
                    className={`rounded-[6px] px-2 py-0.5 ${(k === 'Table') === asTable ? 'bg-card font-semibold text-ink shadow-raised' : 'text-ink-2'}`}>
              {k}
            </button>
          ))}
        </div>
      </div>

      {asTable ? (
        <div className="max-h-[260px] overflow-auto rounded-lg border border-rule">
          <table className="w-full text-[12.5px]">
            <thead className="sticky top-0 bg-paper-raised text-ink-2">
              <tr><th className="px-2 py-1 text-left">{rabi ? 'Days from window start' : 'Days from onset'}</th><th className="px-2 py-1 text-right">This season</th>
                <th className="px-2 py-1 text-right">Normal</th><th className="px-2 py-1 text-right">Usual range</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.x} className="border-t border-rule-soft">
                  <td className="px-2 py-1 font-mono">{r.x > 0 ? `+${r.x}` : r.x}</td>
                  <td className="px-2 py-1 text-right font-mono">{r.cur?.toFixed(2) ?? '—'}</td>
                  <td className="px-2 py-1 text-right font-mono">{r.med?.toFixed(2) ?? '—'}</td>
                  <td className="px-2 py-1 text-right font-mono">{r.p25 != null && r.p75 != null ? `${r.p25.toFixed(2)}–${r.p75.toFixed(2)}` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative">
          <svg viewBox={`0 0 ${W} ${h}`} className="w-full" role="img"
               aria-label={`Village cropland NDVI this season against the normal: ${s.label}`}
               onMouseLeave={() => setHover(null)}
               onMouseMove={(e) => {
                 const box = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
                 const x = ((e.clientX - box.left) / box.width) * W;
                 let best = 0;
                 rows.forEach((r, i) => { if (Math.abs(px(r.x) - x) < Math.abs(px(rows[best].x) - x)) best = i; });
                 setHover(best);
               }}>
            {yTicks.map((t) => (
              <g key={t}>
                <line x1={PAD.l} x2={W - PAD.r} y1={py(t)} y2={py(t)} stroke={GRID} strokeWidth={1} />
                <text x={PAD.l - 6} y={py(t) + 4} textAnchor="end" fontSize={11} fill={AXIS}>{t.toFixed(1)}</text>
              </g>
            ))}
            {xTicks.map((t) => (
              <text key={t} x={px(t)} y={h - 10} textAnchor="middle" fontSize={11} fill={AXIS}>{t === 0 ? zero : t > 0 ? `+${t} d` : `${t} d`}</text>
            ))}
            {x0 <= 0 && x1 >= 0 && (
              <line x1={px(0)} x2={px(0)} y1={PAD.t} y2={h - PAD.b} stroke={AXIS} strokeDasharray="2 3" strokeWidth={1} />
            )}
            {band && <path d={band} fill={BAND} />}
            <path d={path('med')} fill="none" stroke={NORMAL} strokeWidth={2} strokeDasharray="5 4" />
            <path d={path('cur')} fill="none" stroke={CURRENT} strokeWidth={2} />
            {hv && (
              <>
                <line x1={px(hv.x)} x2={px(hv.x)} y1={PAD.t} y2={h - PAD.b} stroke={AXIS} strokeWidth={1} />
                {hv.cur != null && <circle cx={px(hv.x)} cy={py(hv.cur)} r={4} fill={CURRENT} stroke="#fff" strokeWidth={2} />}
                {hv.med != null && <circle cx={px(hv.x)} cy={py(hv.med)} r={4} fill={NORMAL} stroke="#fff" strokeWidth={2} />}
              </>
            )}
            <rect x={PAD.l} y={PAD.t} width={W - PAD.l - PAD.r} height={h - PAD.t - PAD.b} fill="transparent" />
          </svg>
          {hv && (
            <div className="pointer-events-none absolute top-1 rounded-lg border border-rule bg-card px-2.5 py-1.5 text-[12px] shadow-overlay"
                 style={{ left: `${Math.min(70, Math.max(2, (px(hv.x) / W) * 100))}%` }}>
              <p className="font-semibold text-ink">{hv.x === 0 ? (rabi ? 'Sowing-window start' : 'Onset') : `${hv.x > 0 ? '+' : ''}${hv.x} ${fromZero}`}</p>
              <p className="text-ink-2">This season: <b className="font-mono text-ink">{hv.cur?.toFixed(2) ?? 'no image'}</b></p>
              <p className="text-ink-2">Normal: <b className="font-mono text-ink">{hv.med?.toFixed(2) ?? '—'}</b>
                {hv.p25 != null && hv.p75 != null ? <span className="text-ink-muted"> ({hv.p25.toFixed(2)}–{hv.p75.toFixed(2)})</span> : null}</p>
            </div>
          )}
        </div>
      )}
      <p className="text-[12px] text-ink-muted">
        Median NDVI of the village cropland (ESA WorldCover), every 10 days, aligned on each year’s
        {rabi ? ' rabi sowing-window start' : ' monsoon onset'}
        {rabi ? (condition.anchor ? ` (this season ${condition.anchor})` : '') : (onsetDate ? ` (this season ${onsetDate})` : '')}.
        Village-level only; it says nothing about a single farm.
      </p>
    </div>
  );
}
