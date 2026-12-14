'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import type { Frame, ParcelAlert, RasterLegend, StressLook } from '../_lib/types';
import { LineChart, SERIES, type ChartMark, type StageBand } from './charts';
import { INDEX_OPTIONS, fmtValue } from './FarmMapPanel';
import {
  ClassChip, SeverityChip, SkeletonBlock, Tabs, daysBetween, fmtDate, nutrientStatus, sentenceCase, titleCase, todayIso,
} from './ui';

type Tab = 'health' | 'nutrient' | 'pest';
// Risk windows: pest / disease, and heat / cold at a sensitive stage (S5). Never detections.
const PEST_TYPES = ['pest_risk_window', 'disease_risk_window', 'heat_stress_window', 'cold_stress_window'];
const KIND_LABEL: Record<string, string> = {
  disease_risk_window: 'Disease',
  pest_risk_window: 'Pest',
  heat_stress_window: 'Heat at a sensitive stage',
  cold_stress_window: 'Cold at a sensitive stage',
};

/** Value range per layer, so a curve keeps one honest scale from date to date. */
const CURVE_DOMAIN: Record<string, [number, number]> = {
  ndvi: [-0.1, 1], ndre: [-0.1, 0.7], ndmi: [-0.4, 0.6], ndwi: [-0.6, 0.4],
  anomaly: [-3.5, 2], vh: [-30, -8], vv: [-22, -2], stress_class: [0, 100],
};

const TH = 'label-mono whitespace-nowrap border-r border-rule px-2.5 py-2 text-[10.5px] font-medium last:border-r-0';
const TD = 'border-r border-rule-soft px-2.5 py-2 last:border-r-0';

/**
 * Crop condition through the season, one tab each for health, nutrients and pest & disease.
 * Each tab shows a table per satellite pass (or per risk window) and, behind the Charts
 * button, the same season as a chart on the map's stage axis. Picking a row shows that
 * date on the map.
 */
export function ConditionPanel({
  looks, frames, alerts, loading, selectedDate, onPickDate, sowing, legends, bands, marks, xDomain, product,
}: {
  looks: StressLook[];
  frames: Frame[];
  alerts: ParcelAlert[];
  loading: boolean;
  selectedDate: string | null;
  onPickDate: (date: string, product?: string) => void;
  sowing?: string | null;
  legends: Record<string, RasterLegend>;
  bands: StageBand[];
  marks: ChartMark[];
  xDomain?: [string, string];
  /** The map layer: the health chart follows it (NDRE belongs to the nutrient tab). */
  product: string;
}) {
  const [tab, setTab] = useState<Tab>('health');
  const [view, setView] = useState<'table' | 'chart'>('table');
  const byProduct = useMemo(() => {
    const m: Record<string, Frame[]> = {};
    for (const f of frames) (m[f.product] ||= []).push(f);
    for (const k of Object.keys(m)) m[k].sort((a, b) => (a.observed_on < b.observed_on ? -1 : 1));
    return m;
  }, [frames]);
  const mean = (p: string) => Object.fromEntries((byProduct[p] ?? []).map((f) => [f.observed_on, f.stats?.mean]));
  const rows = useMemo(() => [...looks].filter((l) => l.class && l.class !== 'pre_sowing').reverse(), [looks]);
  // Cloud-filled images have no scored look (a fill is never stress evidence); list them as their own rows
  // so the table keeps every date the map steps through.
  const fills = useMemo(() => {
    const seen = new Set(rows.map((l) => l.date));
    return (byProduct.ndvi ?? []).filter((f) => f.imputed && !seen.has(f.observed_on));
  }, [rows, byProduct]);
  const pests = alerts.filter((a) => PEST_TYPES.includes(a.type));
  const nutrientFlags = looks.filter((l) => l.type === 'Nutrient deficiency').length;
  const stageAt = (iso: string) => bands.find((b) => iso >= b.start && iso <= b.end)?.label ?? null;
  const healthLayer = product !== 'ndre' && byProduct[product]?.length ? product : 'ndvi';
  const chartProps = { bands, marks: selectedDate ? [...marks, { x: selectedDate, label: 'Map date', color: '#13201B' }] : marks, xDomain };

  const showChart = view === 'chart';

  return (
    <section aria-label="Crop health status" className="flex h-full min-h-0 flex-col rounded-[14px] border border-rule-strong bg-card shadow-raised">
      <div className="flex items-center justify-between gap-3 border-b border-rule px-5 py-3">
        <div className="min-w-0">
          <h2 className="text-[17px] font-semibold text-ink">Crop health status</h2>
          <p className="text-[12px] text-ink-muted">
            {showChart ? 'The season on the same stage axis as the map' : 'Pick a row to show that date on the map'}
          </p>
        </div>
        <div role="tablist" aria-label="Show as" className="flex shrink-0 rounded-[9px] border border-rule-strong bg-paper-raised p-[3px]">
          {([['table', 'Table'], ['chart', 'Charts']] as const).map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={view === k} onClick={() => setView(k)}
                    className={`h-8 rounded-[7px] px-3 text-[13px] ${view === k ? 'bg-ink font-semibold text-white' : 'text-ink-2 hover:text-ink'}`}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="px-5 pt-2">
        <Tabs<Tab>
          value={tab}
          onChange={setTab}
          tabs={[
            { key: 'health', label: 'Crop health', count: rows.length + fills.length },
            { key: 'nutrient', label: 'Nutrients', count: nutrientFlags || undefined },
            { key: 'pest', label: 'Pest & disease', count: pests.length },
          ]}
        />
      </div>
      <div className={`min-h-0 flex-1 px-5 pb-4 ${showChart && tab !== 'pest' ? 'flex flex-col' : 'overflow-y-auto'}`}>
        {loading ? <SkeletonBlock lines={10} /> : tab === 'health' ? (
          showChart
            ? <LayerChart frames={byProduct[healthLayer] ?? []} product={healthLayer} legend={legends[healthLayer]} {...chartProps} />
            : <HealthTable rows={rows} fills={fills} ndvi={mean('ndvi')} selected={selectedDate} sowing={sowing} stageAt={stageAt}
                           onPick={(d) => onPickDate(d, healthLayer)} />
        ) : tab === 'nutrient' ? (
          showChart
            ? <LayerChart frames={byProduct.ndre ?? []} product="ndre" legend={legends.ndre} {...chartProps} />
            : <NutrientTable rows={rows} fills={fills} ndre={mean('ndre')} selected={selectedDate} stageAt={stageAt}
                             onPick={(d) => onPickDate(d, 'ndre')} />
        ) : showChart ? (
          pests.length
            ? <RiskTimeline alerts={pests} xDomain={xDomain} bands={bands} />
            : <p className="text-[13px] text-ink-muted">No pest or disease risk windows this season.</p>
        ) : (
          <PestTable alerts={pests} />
        )}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ charts */

/** One layer through the season: farm average with the weakest and best 10% of the field. */
function LayerChart({ frames, product, legend, bands, marks, xDomain }: {
  frames: Frame[]; product: string; legend?: RasterLegend; bands: StageBand[]; marks: ChartMark[]; xDomain?: [string, string];
}) {
  const opt = INDEX_OPTIONS.find((o) => o.key === product);
  // The chart fills its box: measure it and give the SVG the same shape (its viewBox is 760 wide).
  const boxRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState<{ w: number; h: number } | null>(null);
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setBox({ w: e.contentRect.width, h: e.contentRect.height }));
    ro.observe(el);
    return () => ro.disconnect();
  }, [frames.length]);
  if (!frames.length) {
    return <p className="rounded-lg bg-rule-soft px-3 py-2 text-[13px] text-ink-muted">No {opt?.short.toLowerCase() ?? product} images yet.</p>;
  }
  const isClass = legend?.kind === 'classes';
  // A class layer (stress map) has no mean: plot the share of the field under stress.
  const stressShare = (f: Frame) => {
    const share = f.stats?.class_share;
    if (!share) return null;
    return Math.round(['2', '3', '4'].reduce((s, k) => s + (share[k] ?? 0), 0) * 100);
  };
  const series = isClass
    ? [{ key: product, label: 'Field under stress (%)', color: SERIES[0], points: frames.map((f) => ({ x: f.observed_on, y: stressShare(f), filled: !!f.imputed })) }]
    : [
      { key: product, label: `${opt?.short ?? product} · farm average`, color: SERIES[0], points: frames.map((f) => ({ x: f.observed_on, y: f.stats?.mean ?? null, filled: !!f.imputed })) },
      { key: `${product}-p90`, label: 'Best 10%', color: '#7FA6E8', dashed: true, points: frames.map((f) => ({ x: f.observed_on, y: f.stats?.p90 ?? null, filled: !!f.imputed })) },
      { key: `${product}-p10`, label: 'Weakest 10%', color: '#D9761E', dashed: true, points: frames.map((f) => ({ x: f.observed_on, y: f.stats?.p10 ?? null, filled: !!f.imputed })) },
    ];
  const fmt = (v: number) => (isClass ? `${Math.round(v)}%` : fmtValue(product, v, legend).replace(/^z /, ''));
  // Room left for the SVG once the series legend (above) and the marks legend (below) are drawn.
  const LEGENDS_PX = 64;
  const svgPx = box ? Math.max(220, box.h - LEGENDS_PX) : 320;
  const height = box && box.w > 0 ? Math.round((svgPx * 760) / box.w) : 380;
  return (
    <div className="flex h-full min-h-[360px] flex-col rounded-[10px] border border-rule-strong px-2 pb-1 pt-2">
      <p className="px-1 text-[12.5px] font-medium text-ink-2">{opt?.label ?? product} through the season</p>
      <div ref={boxRef} className="min-h-0 flex-1 overflow-hidden">
        <LineChart series={series} yDomain={CURVE_DOMAIN[product]} bands={bands} marks={marks} xDomain={xDomain}
                   height={height} format={fmt} markers yTicks={Math.max(4, Math.floor(svgPx / 34))} />
      </div>
    </div>
  );
}

/** Risk windows as bars on the season axis, coloured by severity. */
function RiskTimeline({ alerts, xDomain, bands }: { alerts: ParcelAlert[]; xDomain?: [string, string]; bands: StageBand[] }) {
  if (!alerts.length) return null;
  const days = (iso: string) => Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / 86400000;
  const all = alerts.flatMap((a) => [a.starts, a.expires]).concat(xDomain ?? []).sort();
  const x0 = days(all[0]);
  const x1 = Math.max(days(all[all.length - 1]), x0 + 1);
  const pct = (iso: string) => ((days(iso) - x0) / (x1 - x0)) * 100;
  const today = todayIso();
  const color = (s: string) => (s === 'high' ? '#C2410C' : s === 'moderate' ? '#E07B24' : '#D9B23A');
  const sorted = [...alerts].sort((a, b) => (a.starts < b.starts ? -1 : 1));
  return (
    <div className="mb-3 rounded-[10px] border border-rule-strong px-3 py-2.5">
      <p className="mb-2 text-[12.5px] font-medium text-ink-2">Risk windows through the season</p>
      <div className="relative mb-1 h-4">
        {bands.map((b) => (
          <span key={`${b.start}-${b.label}`} className="absolute top-0 truncate border-l border-rule px-1 text-[10px] text-ink-muted"
                style={{ left: `${Math.max(0, pct(b.start))}%`, width: `${Math.max(0, Math.min(100, pct(b.end)) - Math.max(0, pct(b.start)))}%` }}>
            {sentenceCase(b.label)}
          </span>
        ))}
      </div>
      <div className="relative flex flex-col gap-1">
        {today >= all[0] && today <= all[all.length - 1] && (
          <span className="absolute inset-y-0 w-px bg-ink" style={{ left: `${pct(today)}%` }} title={`Today ${fmtDate(today, false)}`} />
        )}
        {sorted.map((a) => (
          <div key={a.alert_id} className="relative h-5 rounded bg-rule-soft/60">
            <span className="absolute inset-y-0 rounded" title={`${a.agent || titleCase(a.type)}: ${fmtDate(a.starts, false)} → ${fmtDate(a.expires, false)}`}
                  style={{ left: `${pct(a.starts)}%`, width: `${Math.max(1.5, pct(a.expires) - pct(a.starts))}%`, background: color(a.severity) }} />
            <span className="absolute inset-y-0 flex items-center truncate text-[11px] font-medium text-ink"
                  style={{ left: `calc(${Math.min(pct(a.expires), 80)}% + 6px)` }}>
              {a.agent || titleCase(a.type)}
            </span>
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex justify-between font-mono text-[10.5px] text-ink-muted">
        <span>{fmtDate(all[0], false)}</span><span>{fmtDate(all[all.length - 1], false)}</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ tables */

function HealthTable({ rows, fills, ndvi, selected, onPick, sowing, stageAt }: {
  rows: StressLook[]; fills: Frame[]; ndvi: Record<string, number | undefined>; selected: string | null; onPick: (d: string) => void;
  sowing?: string | null; stageAt: (iso: string) => string | null;
}) {
  if (!rows.length && !fills.length) return <p className="text-[13px] text-ink-muted">No satellite passes scored yet.</p>;
  const uncompared = rows.filter((r) => r.class === 'not_compared').length;
  return (
    <>
      {uncompared > 0 && (
        <p className="mb-2 rounded bg-warn-bg px-2 py-1 text-[12.5px] text-warn">
          {uncompared} pass{uncompared === 1 ? '' : 'es'} could not be compared: no other monitored farm of this crop nearby
          and no reference growth curve for it yet.
        </p>
      )}
      <div className="overflow-clip rounded-[10px] border border-rule-strong">
      <table className="w-full table-fixed border-collapse text-[13px]">
        <colgroup>
          <col className="w-[13%]" /><col className="w-[8%]" /><col className="w-[19%]" /><col className="w-[9%]" />
          <col className="w-[21%]" /><col className="w-[20%]" /><col className="w-[10%]" />
        </colgroup>
        <thead className="sticky top-0 z-[1] bg-paper-raised shadow-[inset_0_-1px_0_#C9D2CD]">
          <tr>
            <th className={`${TH} text-left`}>Date</th>
            <th className={`${TH} text-right`}>DAS</th>
            <th className={`${TH} text-left`}>Stage</th>
            <th className={`${TH} text-right`}>NDVI</th>
            <th className={`${TH} text-left`}>Condition</th>
            <th className={`${TH} text-left`}>Stress type</th>
            <th className={`${TH} text-right`} title="Share of the field below similar fields">Area</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {merge(rows, fills).map((it) => {
            const date = it.fill ? it.fill.observed_on : it.look!.date;
            const l = it.look;
            const v = ndvi[date];
            return (
              <tr key={date} onClick={() => onPick(date)} aria-selected={selected === date}
                  className={`cursor-pointer hover:bg-paper-raised ${selected === date ? 'bg-[#EDF7D6]' : ''}`}>
                <td className={`${TD} whitespace-nowrap`}>{fmtDate(date, false)}</td>
                <td className={`${TD} text-right font-mono tabular`}>{sowing ? daysBetween(sowing, date) : l?.das ?? '—'}</td>
                <td className={`${TD} truncate text-ink-2`} title={sentenceCase(stageAt(date))}>{sentenceCase(stageAt(date))}</td>
                <td className={`${TD} text-right font-mono tabular`} title={it.fill ? 'Estimated from the clear passes around this date' : undefined}>
                  {v != null ? v.toFixed(2) : '—'}
                </td>
                <td className={TD}>
                  {it.fill ? <CloudChip f={it.fill} /> : <><ClassChip cls={l!.class} />{l!.confirmed ? <span className="ml-1 text-ink-muted">· persisting</span> : null}</>}
                </td>
                <td className={`${TD} text-ink-2`} title={l?.type ? STRESS_TYPE_HELP[l.type] : undefined}>{stressType(l?.type)}</td>
                <td className={`${TD} text-right font-mono tabular`}>{l?.stressed_fraction != null ? `${Math.round(l.stressed_fraction * 100)}%` : '—'}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      <p className="mt-2 text-[12px] text-ink-muted">
        Satellites show stress, not its exact cause. Check the field before acting.
        {fills.length > 0 && ' Cloudy dates show an estimated index; stress is judged on clear passes only.'}
      </p>
    </>
  );
}

function NutrientTable({ rows, fills, ndre, selected, onPick, stageAt }: {
  rows: StressLook[]; fills: Frame[]; ndre: Record<string, number | undefined>; selected: string | null; onPick: (d: string) => void;
  stageAt: (iso: string) => string | null;
}) {
  const scored = rows.filter((l) => l.z?.ndre != null && l.class !== 'establishing');
  const latest = nutrientStatus(scored[0]?.z?.ndre);
  if (!rows.length && !fills.length) return <p className="text-[13px] text-ink-muted">No satellite passes scored yet.</p>;
  return (
    <>
      {latest ? (
        <div className="mb-2 flex items-start gap-2 rounded-lg border border-rule px-2.5 py-1.5">
          <span className="mt-1 inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: latest.color }} aria-hidden />
          <p className="text-[13px] text-ink-2"><b>{latest.label}.</b> {latest.text} (latest {fmtDate(scored[0].date, false)})</p>
        </div>
      ) : (
        <p className="mb-2 text-[12.5px] text-ink-muted">No red-edge comparison yet: it needs other monitored farms of the same crop nearby. NDRE is shown as measured.</p>
      )}
      <div className="overflow-clip rounded-[10px] border border-rule-strong">
      <table className="w-full border-collapse text-[13.5px]">
        <thead className="sticky top-0 z-[1] bg-paper-raised shadow-[inset_0_-1px_0_#C9D2CD]">
          <tr>
            <th className={`${TH} text-left`}>Date</th>
            <th className={`${TH} text-left`}>Stage</th>
            <th className={`${TH} text-right`}>NDRE</th>
            <th className={`${TH} text-right`}>vs similar (z)</th>
            <th className={`${TH} text-left`}>Chlorophyll vs similar fields</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {merge(rows, fills).map((it) => {
            if (it.fill) {
              const d = it.fill.observed_on;
              return (
                <tr key={d} onClick={() => onPick(d)} aria-selected={selected === d}
                    className={`cursor-pointer hover:bg-paper-raised ${selected === d ? 'bg-[#EDF7D6]' : ''}`}>
                  <td className={`${TD} whitespace-nowrap`}>{fmtDate(d, false)}</td>
                  <td className={`${TD} whitespace-nowrap text-ink-2`}>{sentenceCase(stageAt(d))}</td>
                  <td className={`${TD} text-right font-mono tabular`} title="Estimated from the clear passes around this date">
                    {ndre[d] != null ? ndre[d]!.toFixed(2) : '—'}
                  </td>
                  <td className={`${TD} text-right font-mono tabular`}>—</td>
                  <td className={TD}><CloudChip f={it.fill} /></td>
                </tr>
              );
            }
            const l = it.look!;
            const s = l.class === 'establishing' ? null : nutrientStatus(l.z?.ndre);
            const flagged = l.type === 'Nutrient deficiency';
            return (
              <tr key={l.date} onClick={() => onPick(l.date)} aria-selected={selected === l.date}
                  className={`cursor-pointer hover:bg-paper-raised ${selected === l.date ? 'bg-[#EDF7D6]' : ''}`}>
                <td className={`${TD} whitespace-nowrap`}>{fmtDate(l.date, false)}</td>
                <td className={`${TD} whitespace-nowrap text-ink-2`}>{sentenceCase(stageAt(l.date))}</td>
                <td className={`${TD} text-right font-mono tabular`}>{ndre[l.date] != null ? ndre[l.date]!.toFixed(2) : '—'}</td>
                <td className={`${TD} text-right font-mono tabular`}>{l.z?.ndre != null ? l.z.ndre.toFixed(1) : '—'}</td>
                <td className={TD}>
                  {s ? (
                    <span className="inline-flex items-center gap-1.5">
                      <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} aria-hidden />{s.label}
                    </span>
                  ) : l.class === 'establishing' ? 'Establishing' : '—'}
                  {flagged ? <span className="ml-1 font-semibold text-warn">· deficiency flagged</span> : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      <p className="mt-2 text-[12px] text-ink-muted">Red-edge chlorophyll compared with similar fields. It is not a nitrogen test, a soil test or a fertiliser rate, and it does not say why a field is lower.</p>
    </>
  );
}

/** Scored looks and cloud-filled dates in one list, newest first. */
function merge(rows: StressLook[], fills: Frame[]): Array<{ look?: StressLook; fill?: Frame }> {
  return [...rows.map((look) => ({ look, d: look.date })), ...fills.map((fill) => ({ fill, d: fill.observed_on }))]
    .sort((a, b) => (a.d < b.d ? 1 : -1));
}

/** A cloudy pass whose index was filled: shown like a condition, with how clear the pass was. */
function CloudChip({ f }: { f: Frame }) {
  const clear = f.clear_fraction != null ? Math.round(f.clear_fraction * 100) : null;
  return (
    <span className="inline-flex items-center gap-1.5 text-ink-2"
          title={f.quality ? `Index estimated from the clear passes around it (${Math.round(f.quality.confidence * 100)}% confidence)` : undefined}>
      <span className="inline-block h-2 w-2 rounded-full bg-[#9AA6A0]" aria-hidden />
      Cloudy{clear != null ? ` (${clear}% clear)` : ''}
    </span>
  );
}

/** Engine stress types in plain field words (the engine's own names stay in the data). */
const STRESS_TYPE_NAMES: Record<string, string> = {
  'Canopy damage (cause unconfirmed)': 'Sudden canopy loss',
  'Sub-optimal growth': 'Slow growth',
};
const STRESS_TYPE_HELP: Record<string, string> = {
  'Canopy damage (cause unconfirmed)': 'A sharp, patchy drop since the last pass: lodging, hail, grazing, pest attack or part of the field cut. Check the field.',
  'Sub-optimal growth': 'Greening more slowly than similar fields of the same age.',
  'Water stress': 'Canopy moisture low and the soil dry.',
  'Nutrient deficiency': 'Chlorophyll (red-edge) low against similar fields.',
  Waterlogging: 'Standing water or saturated soil after heavy rain.',
};
function stressType(t?: string | null): string {
  return t ? STRESS_TYPE_NAMES[t] ?? t : '—';
}

function PestTable({ alerts }: { alerts: ParcelAlert[] }) {
  if (!alerts.length) return <p className="text-[13px] text-ink-muted">No pest or disease risk windows this season.</p>;
  const t = todayIso();
  const when = (a: ParcelAlert) => (a.starts <= t && a.expires >= t ? 'Open now' : a.starts > t ? 'Coming up' : 'Past');
  const order = { 'Open now': 0, 'Coming up': 1, Past: 2 } as const;
  const sorted = [...alerts].sort((a, b) => order[when(a)] - order[when(b)] || (a.starts < b.starts ? 1 : -1));
  return (
    <>
      <div className="overflow-clip rounded-[10px] border border-rule-strong">
      <table className="w-full border-collapse text-[13.5px]">
        <thead className="sticky top-0 z-[1] bg-paper-raised shadow-[inset_0_-1px_0_#C9D2CD]">
          <tr>
            <th className={`${TH} text-left`}>Pest, disease or weather</th>
            <th className={`${TH} text-left`}>Window</th>
            <th className={`${TH} text-left`}>Stage</th>
            <th className={`${TH} text-left`}>Risk</th>
            <th className={`${TH} text-left`}>Status</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {sorted.map((a) => {
            const w = when(a);
            return (
              <tr key={a.alert_id}>
                <td className={TD}>
                  <span className="font-medium text-ink">{a.agent || titleCase(a.type)}</span>
                  <span className="block text-[12px] text-ink-muted">
                    {KIND_LABEL[a.type] ?? titleCase(a.type)}{a.evidence?.forecast ? ' · from forecast' : ''}
                  </span>
                </td>
                <td className={`${TD} whitespace-nowrap`}>{fmtDate(a.starts, false)} → {fmtDate(a.expires, false)}</td>
                <td className={`${TD} text-ink-2`}>{a.stage ? sentenceCase(a.stage) : '—'}</td>
                <td className={TD}><SeverityChip severity={a.severity} /></td>
                <td className={`${TD} whitespace-nowrap ${w === 'Open now' ? 'font-semibold text-bad' : w === 'Coming up' ? 'text-warn' : 'text-ink-muted'}`}>{w}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      <p className="mt-2 text-[12px] text-ink-muted">Weather and crop stage favour these pests and diseases, or bring heat or cold at a sensitive stage. They are risk windows, not detections or observed damage.</p>
    </>
  );
}
