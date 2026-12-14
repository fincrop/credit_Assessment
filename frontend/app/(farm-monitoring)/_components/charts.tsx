'use client';

import { useMemo, useRef, useState } from 'react';

/** Index series colours: blue / orange / teal, told apart by lightness too (moisture is also dashed). */
export const SERIES = ['#2F6FDE', '#D9761E', '#0E7C70'] as const;

export interface Series {
  key: string;
  label: string;
  color: string;
  /** ``filled``: an estimated value (a cloud-filled image), drawn as a hollow dot. */
  points: Array<{ x: string; y: number | null; filled?: boolean }>;
  dashedFrom?: string; // ISO date from which the line is a forecast (dashed)
  dashed?: boolean; // the whole line dashed (a second encoding beside colour)
}

/** A crop-stage span drawn behind a time chart. */
export interface StageBand {
  start: string;
  end: string;
  label: string;
}

/** A dated event drawn as a vertical rule (sowing, canopy start, today). */
export interface ChartMark {
  x: string;
  label: string;
  color?: string;
}

const W = 760;
const PAD = { l: 44, r: 14, t: 36, b: 28 };
const AXIS = '#5F6F68';
const GRID = '#E1E6E3';
const BAND_FILL = ['#F5F9F1', '#FFFFFF'];
/** Stage strip above the plot: one step darker per stage, earth tones once the crop matures. */
const STRIP = ['#E4EFD6', '#CFE3B4', '#B5D48F', '#98C26E', '#7FB25A', '#D9CBA6', '#C7B286', '#B49B6B'];

function dayNum(iso: string): number {
  return Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / 86400000;
}

function fmtDate(iso: string): string {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
}

function ticks(min: number, max: number, n = 4): number[] {
  if (!(max > min)) return [min];
  const raw = (max - min) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}

/** About five evenly spaced date ticks across [x0, x1] (day numbers). */
function dateTicks(x0: number, x1: number): string[] {
  const n = 5;
  return Array.from({ length: n }, (_, i) => {
    const d = new Date((x0 + ((x1 - x0) * i) / (n - 1)) * 86400000);
    return d.toISOString().slice(0, 10);
  });
}

function useHover(xs: string[], sxInv: (px: number) => number) {
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<string | null>(null);
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const svg = ref.current;
    if (!svg || !xs.length) return;
    const box = svg.getBoundingClientRect();
    const t = sxInv(((e.clientX - box.left) / box.width) * W);
    let best = xs[0];
    for (const x of xs) if (Math.abs(dayNum(x) - t) < Math.abs(dayNum(best) - t)) best = x;
    setHover(best);
  };
  return { ref, hover, onMove, onLeave: () => setHover(null) };
}

/** Stage bands, their labels and dated marks, clipped to the plot. Shared by both charts. */
function Backdrop({ bands, marks, sx, x0, x1, H }: {
  bands?: StageBand[]; marks?: ChartMark[]; sx: (iso: string) => number; x0: number; x1: number; H: number;
}) {
  const clamp = (iso: string) => Math.max(PAD.l, Math.min(W - PAD.r, sx(iso)));
  const inside = (iso: string) => dayNum(iso) >= x0 && dayNum(iso) <= x1;
  return (
    <g>
      {bands?.map((b, i) => {
        const a = clamp(b.start);
        const z = clamp(b.end);
        if (z - a < 1) return null;
        return (
          <g key={`${b.label}-${b.start}`}>
            <rect x={a} y={PAD.t} width={z - a} height={H - PAD.b - PAD.t} fill={BAND_FILL[i % 2]} />
            <rect x={a + 0.5} y={4} width={Math.max(0, z - a - 1)} height={22} rx={3} fill={STRIP[Math.min(i, STRIP.length - 1)]} />
            {z - a > 30 && (
              <text x={a + (z - a) / 2} y={19} textAnchor="middle" fontSize={11.5} fontWeight={600} fill="#13201B">
                {fitLabel(b.label, z - a)}
              </text>
            )}
            <title>{`${b.label}: ${fmtDate(b.start)} – ${fmtDate(b.end)}`}</title>
          </g>
        );
      })}
      {marks?.filter((m) => inside(m.x)).map((m) => (
        <g key={`${m.label}-${m.x}`}>
          <line x1={sx(m.x)} x2={sx(m.x)} y1={PAD.t} y2={H - PAD.b} stroke={m.color ?? '#13201B'} strokeDasharray="4 3" strokeWidth={1.25} />
        </g>
      ))}
    </g>
  );
}

/** Stage name shortened to fit its band (about 6.5 px per character at 11.5 px). */
function fitLabel(label: string, width: number): string {
  const raw = label.replace(/_/g, ' ').trim();
  const text = (raw.toLowerCase() === 'fill' ? 'Grain / fruit fill' : raw).replace(/^\w/, (c) => c.toUpperCase());
  const max = Math.floor((width - 8) / 6.6);
  return text.length <= max ? text : max >= 4 ? `${text.slice(0, max - 1)}…` : '';
}

function MarkLegend({ marks }: { marks?: ChartMark[] }) {
  if (!marks?.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-ink-2">
      {marks.map((m) => (
        <span key={`${m.label}-${m.x}`} className="flex items-center gap-1.5">
          <span className="inline-block h-3 w-0 border-l border-dashed" style={{ borderColor: m.color ?? '#13201B' }} aria-hidden />
          {m.label} · {fmtDate(m.x)}
        </span>
      ))}
    </div>
  );
}

function domainOf(xs: string[], xDomain?: [string, string]): [number, number] {
  if (xDomain) {
    const a = dayNum(xDomain[0]);
    return [a, Math.max(dayNum(xDomain[1]), a + 1)];
  }
  const a = xs.length ? dayNum(xs[0]) : 0;
  return [a, xs.length ? Math.max(dayNum(xs[xs.length - 1]), a + 1) : 1];
}

/** Line chart over dates: one y-axis, stage bands, dated marks, crosshair + tooltip. */
export function LineChart({
  series,
  height = 220,
  yLabel,
  yDomain,
  xDomain,
  bands,
  marks,
  format = (v: number) => v.toFixed(2),
  markers = false,
  yTicks = 4,
}: {
  series: Series[];
  height?: number;
  yLabel?: string;
  yDomain?: [number, number];
  xDomain?: [string, string];
  bands?: StageBand[];
  marks?: ChartMark[];
  format?: (v: number) => string;
  /** Dots on every point. Off by default: only the latest and the hovered point are marked. */
  markers?: boolean;
  /** About how many value labels on the y-axis (rounded to a clean step). */
  yTicks?: number;
}) {
  const xs = useMemo(
    () => Array.from(new Set(series.flatMap((s) => s.points.filter((p) => p.y != null).map((p) => p.x)))).sort(),
    [series]
  );
  const vals = series.flatMap((s) => s.points.map((p) => p.y).filter((v): v is number => v != null));
  const [x0, x1] = domainOf(xs, xDomain);
  const span = W - PAD.l - PAD.r;
  const { ref, hover, onMove, onLeave } = useHover(xs, (px) => x0 + ((px - PAD.l) / span) * (x1 - x0));
  if (!xs.length || !vals.length) return <p className="py-8 text-center text-sm text-ink-muted">No values yet.</p>;
  let [y0, y1] = yDomain ?? [Math.min(...vals), Math.max(...vals)];
  if (!yDomain) {
    const pad = (y1 - y0 || Math.abs(y1) || 1) * 0.1;
    y0 -= pad;
    y1 += pad;
  }
  const H = height;
  const sx = (iso: string) => PAD.l + ((dayNum(iso) - x0) / (x1 - x0)) * span;
  const sy = (v: number) => PAD.t + (1 - (v - y0) / (y1 - y0)) * (H - PAD.t - PAD.b);

  const path = (pts: Array<{ x: string; y: number | null }>) => {
    let d = '';
    let pen = false;
    for (const p of pts) {
      if (p.y == null) {
        pen = false;
        continue;
      }
      d += `${pen ? 'L' : 'M'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`;
      pen = true;
    }
    return d;
  };

  return (
    <div className="relative">
      {series.length >= 2 && <Legend items={series.map((s) => ({ label: s.label, color: s.color, dashed: s.dashed }))} />}
      <svg
        ref={ref}
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full select-none"
        role="img"
        aria-label={`${series.map((s) => s.label).join(', ')} from ${fmtDate(xs[0])} to ${fmtDate(xs[xs.length - 1])}`}
        onMouseMove={onMove}
        onMouseLeave={onLeave}
      >
        <Backdrop bands={bands} marks={marks} sx={sx} x0={x0} x1={x1} H={H} />
        {ticks(y0, y1, yTicks).map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(t)} y2={sy(t)} stroke={GRID} strokeWidth={1} />
            <text x={PAD.l - 6} y={sy(t) + 3} textAnchor="end" fontSize={11.5} fill={AXIS} style={{ fontFamily: 'var(--font-mono)' }}>{format(t)}</text>
          </g>
        ))}
        {yLabel && <text x={PAD.l} y={10} fontSize={11.5} fill={AXIS}>{yLabel}</text>}
        {dateTicks(x0, x1).map((x, i, all) => (
          <text key={x} x={sx(x)} y={H - 8} fontSize={11.5} fill={AXIS} style={{ fontFamily: 'var(--font-mono)' }}
                textAnchor={i === 0 ? 'start' : i === all.length - 1 ? 'end' : 'middle'}>{fmtDate(x)}</text>
        ))}
        {series.map((s) => {
          const solid = s.dashedFrom ? s.points.filter((p) => p.x <= s.dashedFrom!) : s.points;
          const dashed = s.dashedFrom ? s.points.filter((p) => p.x >= s.dashedFrom!) : [];
          const last = [...solid].reverse().find((p) => p.y != null);
          return (
            <g key={s.key}>
              <path d={path(solid)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round"
                    strokeDasharray={s.dashed ? '5 4' : undefined} />
              {dashed.length > 1 && <path d={path(dashed)} fill="none" stroke={s.color} strokeWidth={2} strokeDasharray="4 4" opacity={0.7} />}
              {s.points.map((p) => {
                if (p.y == null) return null;
                const on = hover === p.x || (markers && !hover) || (!hover && p === last);
                if (!on) return null;
                const r = hover === p.x ? 4.5 : 3.5;
                // A cloud-filled value: hollow dot, so estimates never look like clear passes.
                return p.filled
                  ? <circle key={p.x} cx={sx(p.x)} cy={sy(p.y)} r={r} fill="#fff" stroke={s.color} strokeWidth={2} strokeDasharray="2 1.5" />
                  : <circle key={p.x} cx={sx(p.x)} cy={sy(p.y)} r={r} fill={s.color} stroke="#fff" strokeWidth={2} />;
              })}
            </g>
          );
        })}
        {hover && <line x1={sx(hover)} x2={sx(hover)} y1={PAD.t} y2={H - PAD.b} stroke="#A9B5AF" strokeWidth={1} />}
      </svg>
      <MarkLegend marks={marks} />
      {series.some((s) => s.points.some((p) => p.filled && p.y != null)) && (
        <p className="mt-1 flex items-center gap-1.5 text-[12.5px] text-ink-muted">
          <svg width="12" height="12" aria-hidden><circle cx="6" cy="6" r="4" fill="#fff" stroke={series[0].color} strokeWidth="2" strokeDasharray="2 1.5" /></svg>
          Hollow dot: a cloudy pass whose gaps were filled (estimate, not a clear observation)
        </p>
      )}
      {hover && (
        <Tooltip leftPct={(sx(hover) / W) * 100}>
          <p className="font-semibold text-ink">{fmtDate(hover)}</p>
          {bandAt(bands, hover) && <p className="text-ink-muted">{bandAt(bands, hover)}</p>}
          {series.map((s) => {
            const p = s.points.find((q) => q.x === hover);
            return (
              <p key={s.key} className="flex items-center gap-1.5 text-ink-2">
                <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
                {s.label}: <span className="font-mono tabular text-ink">{p?.y != null ? format(p.y) : '—'}</span>
                {s.dashedFrom && hover > s.dashedFrom ? <span className="text-ink-muted">(forecast)</span> : null}
                {p?.filled ? <span className="text-warn">(cloud-filled estimate)</span> : null}
              </p>
            );
          })}
        </Tooltip>
      )}
    </div>
  );
}

function bandAt(bands: StageBand[] | undefined, iso: string): string | null {
  return bands?.find((b) => b.start <= iso && iso < b.end)?.label ?? null;
}

/** Daily bars (rain) from zero, optional running total on its own scale, stage bands, forecast bars light. */
export function BarChart({
  points,
  color,
  height = 190,
  unit,
  forecastFrom,
  xDomain,
  bands,
  marks,
  cumulative = false,
}: {
  points: Array<{ x: string; y: number | null }>;
  color: string;
  height?: number;
  unit: string;
  forecastFrom?: string;
  xDomain?: [string, string];
  bands?: StageBand[];
  marks?: ChartMark[];
  /** Draw the running total (observed days only) as a line on a right-hand scale. */
  cumulative?: boolean;
}) {
  const xs = points.map((p) => p.x);
  const [x0, x1] = domainOf(xs, xDomain);
  const span = W - PAD.l - PAD.r;
  const { ref, hover, onMove, onLeave } = useHover(xs, (px) => x0 + ((px - PAD.l) / span) * (x1 - x0 + 1));
  if (!xs.length) return <p className="py-8 text-center text-sm text-ink-muted">No weather yet.</p>;
  const vals = points.map((p) => p.y ?? 0);
  const y1 = Math.max(...vals, 1) * 1.1;
  const H = height;
  const bw = Math.max(1, span / (x1 - x0 + 1) - 1.5);
  const sx = (iso: string) => PAD.l + ((dayNum(iso) - x0) / (x1 - x0 + 1)) * span;
  const sy = (v: number) => PAD.t + (1 - v / y1) * (H - PAD.t - PAD.b);

  const totals = points
    .filter((p) => !forecastFrom || p.x <= forecastFrom)
    .reduce<{ x: string; y: number }[]>((acc, p) => {
      acc.push({ x: p.x, y: (acc.length ? acc[acc.length - 1].y : 0) + (p.y ?? 0) });
      return acc;
    }, []);
  const running = totals.length ? totals[totals.length - 1].y : 0;
  const cMax = Math.max(running, 1) * 1.05;
  const cy = (v: number) => PAD.t + (1 - v / cMax) * (H - PAD.t - PAD.b);
  const hp = hover ? points.find((p) => p.x === hover) : null;
  const hTotal = hover ? totals.find((t) => t.x === hover)?.y : undefined;

  return (
    <div className="relative">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} className="h-auto w-full select-none" role="img"
           aria-label={`Daily ${unit}${cumulative ? ` with running total ${running.toFixed(0)} ${unit}` : ''}`}
           onMouseMove={onMove} onMouseLeave={onLeave}>
        <Backdrop bands={bands} marks={marks} sx={sx} x0={x0} x1={x1} H={H} />
        {ticks(0, y1).map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(t)} y2={sy(t)} stroke={GRID} strokeWidth={1} />
            <text x={PAD.l - 6} y={sy(t) + 3} textAnchor="end" fontSize={11.5} fill={AXIS} style={{ fontFamily: 'var(--font-mono)' }}>{t}</text>
          </g>
        ))}
        {dateTicks(x0, x1).map((x, i, all) => (
          <text key={`${x}-${i}`} x={sx(x)} y={H - 8} fontSize={11.5} fill={AXIS} style={{ fontFamily: 'var(--font-mono)' }}
                textAnchor={i === 0 ? 'start' : i === all.length - 1 ? 'end' : 'middle'}>{fmtDate(x)}</text>
        ))}
        {points.map((p) => {
          const v = p.y ?? 0;
          if (v <= 0) return null;
          const fc = forecastFrom != null && p.x > forecastFrom;
          const top = sy(v);
          return (
            <rect key={p.x} x={sx(p.x)} y={top} width={bw} height={H - PAD.b - top} rx={Math.min(1.5, bw / 2)}
                  fill={color} fillOpacity={fc ? 0.3 : hover === p.x ? 1 : 0.55}
                  stroke={fc ? color : 'none'} strokeDasharray={fc ? '2 2' : undefined} />
          );
        })}
        {cumulative && totals.length > 1 && (
          <g>
            <path d={totals.map((t, i) => `${i ? 'L' : 'M'}${(sx(t.x) + bw / 2).toFixed(1)},${cy(t.y).toFixed(1)}`).join('')}
                  fill="none" stroke="#234E9E" strokeWidth={2.25} strokeLinejoin="round" />
            <text x={W - PAD.r} y={Math.max(PAD.t + 10, cy(running) - 6)} textAnchor="end" fontSize={10} fill="#234E9E"
                  style={{ fontFamily: 'var(--font-mono)' }}>{running.toFixed(0)} {unit} total</text>
          </g>
        )}
        {forecastFrom && dayNum(forecastFrom) < x1 && (
          <g>
            <line x1={sx(forecastFrom) + bw + 1} x2={sx(forecastFrom) + bw + 1} y1={PAD.t} y2={H - PAD.b}
                  stroke="#A9B5AF" strokeDasharray="3 3" />
            <text x={sx(forecastFrom) + bw + 4} y={PAD.t + 9} fontSize={11.5} fill={AXIS}>forecast →</text>
          </g>
        )}
      </svg>
      <MarkLegend marks={marks} />
      {hp && (
        <Tooltip leftPct={((sx(hp.x) + bw / 2) / W) * 100}>
          <p className="font-semibold text-ink">{fmtDate(hp.x)}{forecastFrom && hp.x > forecastFrom ? ' (forecast)' : ''}</p>
          {bandAt(bands, hp.x) && <p className="text-ink-muted">{bandAt(bands, hp.x)}</p>}
          <p className="font-mono tabular text-ink-2">{(hp.y ?? 0).toFixed(1)} {unit}</p>
          {cumulative && hTotal != null && <p className="font-mono tabular text-info">{hTotal.toFixed(0)} {unit} so far</p>}
        </Tooltip>
      )}
    </div>
  );
}

export function Legend({ items }: { items: Array<{ label: string; color: string; dashed?: boolean }> }) {
  return (
    <div className="mb-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px] font-medium text-ink-2">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5">
          <span className="inline-block h-0 w-4" style={{ borderTop: `2px ${i.dashed ? 'dashed' : 'solid'} ${i.color}` }} aria-hidden />
          {i.label}
        </span>
      ))}
    </div>
  );
}

function Tooltip({ leftPct, children }: { leftPct: number; children: React.ReactNode }) {
  const right = leftPct > 60;
  return (
    <div
      className="pointer-events-none absolute top-8 z-10 rounded-lg border border-rule bg-card/95 px-2.5 py-1.5 text-xs shadow-raised"
      style={right ? { right: `${100 - leftPct + 2}%` } : { left: `${leftPct + 2}%` }}
    >
      {children}
    </div>
  );
}

/* ------------------------------------------------------------------ stage bands */

/**
 * Stage spans from dated stage labels (each image carries the stage the model
 * gave it). A span runs from its first date to the next span's first date;
 * the last one runs to `end`.
 */
export function stageBands(dated: Array<{ date: string; stage?: string | null }>, end?: string | null): StageBand[] {
  const rows = dated
    .filter((d) => d.stage)
    .sort((a, b) => (a.date < b.date ? -1 : 1));
  const out: StageBand[] = [];
  for (const r of rows) {
    const label = String(r.stage).replace(/_/g, ' ');
    const prev = out[out.length - 1];
    if (prev && prev.label === label) continue;
    if (prev) prev.end = r.date;
    out.push({ start: r.date, end: r.date, label });
  }
  if (out.length) {
    const last = out[out.length - 1];
    last.end = end && end > last.start ? end : last.start;
  }
  return out.filter((b) => b.end > b.start);
}
