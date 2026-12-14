'use client';

/**
 * Cluster Analysis › Regional compare.
 *
 * The client's farms (and, for lenders, farmers) rolled up one level below the
 * top-bar scope: states, then districts, then villages. Three lenses:
 *   Crop health      health split, stressed share, open risk windows, stale imagery
 *   Season progress  stage mix, median days after sowing, harvest in 30 days
 *   Credit           average KBS, band split, weak plots (Credit logins only)
 * Tick up to four regions to put them side by side. Totals only: no farm rows.
 * The crop-map circles comparison lives in the second tab.
 */

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '../../components/providers/AuthProvider';
import { useScope } from '../../components/shell/ScopeProvider';
import { INDIA_DISTRICTS, INDIA_STATES } from '../../lib/india_lgd_data';
import { KBS_BANDS, NO_BAND, bandChipStyle, bandForIndex, toKbsScore } from '../../lib/kbsScore';
import type { CreditAgg, FarmAgg, RegionCompare, RegionRow } from '../../lib/regionCompare';
import { CircleCompare } from '../_components/CircleCompare';

type Tab = 'regions' | 'circles';
type Lens = 'health' | 'progress' | 'credit';

interface Payload extends RegionCompare {
  sources: Record<string, { available: boolean; error?: string }>;
  as_of: string;
}

const HEALTH: Array<{ key: keyof FarmAgg['health']; label: string; color: string }> = [
  { key: 'healthy', label: 'Healthy', color: '#2E8B57' },
  { key: 'mild', label: 'Mild stress', color: '#D9B23A' },
  { key: 'moderate', label: 'Moderate stress', color: '#E07B24' },
  { key: 'severe', label: 'Severe stress', color: '#C2410C' },
];
const NO_SCORE = '#C9D2CD';
/** Ordinal ramp for stages, youngest (light) to oldest (dark); harvested-type stages end brown. */
const STAGE_RAMP = ['#E3EED2', '#C5E0A0', '#97C96A', '#5FA845', '#2E7D32', '#1C5E22', '#A68A5B', '#7A5C35'];
const MAX_PICK = 4;

const pct = (n: number, d: number) => (d > 0 ? Math.round((n / d) * 100) : null);
const sentence = (s: string) => s.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
const levelNoun = (l: RegionCompare['level']) => (l === 'state' ? 'State' : l === 'district' ? 'District' : 'Village');

function stressedPct(f: FarmAgg | null): number | null {
  if (!f || !f.scored) return null;
  return pct(f.health.mild + f.health.moderate + f.health.severe, f.scored);
}

function weakPct(c: CreditAgg | null): number | null {
  return c && c.scored_plots ? pct(c.weak_plots, c.scored_plots) : null;
}

export default function ClusterPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const scope = useScope();
  const [tab, setTab] = useState<Tab>('regions');
  const [lensChoice, setLens] = useState<Lens>('health');
  const [crop, setCrop] = useState('');
  const [data, setData] = useState<Payload | null>(null);
  // Loading and errors belong to one query: busy until that query has answered.
  const [doneFor, setDoneFor] = useState<string | null>(null);
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const [picked, setPicked] = useState<string[]>([]);

  useEffect(() => {
    if (!loading && !user) router.replace('/login?callbackUrl=/clusters');
  }, [loading, user, router]);

  const stateName = scope.state?.name ?? '';
  const districtName = scope.district?.name ?? '';
  const query = (() => {
    const qs = new URLSearchParams();
    if (stateName) qs.set('state', stateName);
    if (districtName) qs.set('district', districtName);
    if (crop) qs.set('crop', crop);
    return qs.toString();
  })();
  const busy = doneFor !== query;
  const error = failure?.key === query ? failure.message : null;
  useEffect(() => {
    if (!user || tab !== 'regions') return;
    let cancelled = false;
    fetch(`/api/clusters/regions?${query}`, { credentials: 'include' })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error || 'Could not load the regions');
        if (!cancelled) {
          setData(body as Payload);
          setFailure(null);
        }
      })
      .catch((e) => !cancelled && setFailure({ key: query, message: e instanceof Error ? e.message : 'Could not load the regions' }))
      .finally(() => !cancelled && setDoneFor(query));
    return () => {
      cancelled = true;
    };
  }, [user, tab, query]);

  // A new level or crop is a new comparison (reset while rendering, not in an effect).
  const [pickedFor, setPickedFor] = useState(query);
  if (pickedFor !== query) {
    setPickedFor(query);
    setPicked([]);
  }

  const hasCredit = !!data?.sources.credit?.available;
  const hasFarm = !!data?.sources.farm?.available;
  // The credit lens needs credit data: shown as health while there is none.
  const lens: Lens = lensChoice === 'credit' && data && !hasCredit ? 'health' : lensChoice;

  const stageOrder = useMemo(() => {
    if (!data) return [];
    const seen = new Set<string>();
    for (const r of data.regions) Object.keys(r.farm?.stages ?? {}).forEach((s) => seen.add(s));
    return [...data.stage_order.filter((s) => seen.has(s)), ...[...seen].filter((s) => !data.stage_order.includes(s))];
  }, [data]);
  const stageColor = (s: string) => STAGE_RAMP[Math.min(STAGE_RAMP.length - 1, Math.round((stageOrder.indexOf(s) / Math.max(1, stageOrder.length - 1)) * (STAGE_RAMP.length - 1)))];

  const drill = (r: RegionRow) => {
    if (!data || r.name === 'Unknown') return;
    if (data.level === 'state') {
      const s = INDIA_STATES.find((x) => x.name.toLowerCase() === r.name.toLowerCase());
      if (s) scope.setState({ code: s.lgd_code, name: s.name });
    } else if (data.level === 'district' && scope.state) {
      const d = INDIA_DISTRICTS.find((x) => x.state_lgd_code === scope.state!.code && x.name.toLowerCase() === r.name.toLowerCase());
      scope.setDistrict({ code: d?.lgd_code ?? r.name, name: d?.name ?? r.name });
    }
  };

  const toggle = (key: string) =>
    setPicked((cur) => (cur.includes(key) ? cur.filter((k) => k !== key) : cur.length >= MAX_PICK ? cur : [...cur, key]));

  if (loading || !user) {
    return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>;
  }

  const total = data?.total;
  const regions = data?.regions ?? [];
  const chosen = regions.filter((r) => picked.includes(r.key));
  const canDrill = data?.level !== 'village';

  return (
    <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-5 px-4 py-6 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">Cluster Analysis · {scope.label}</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">
            {tab === 'regions' ? 'Regional compare' : 'Crop-map circles'}
          </h1>
        </div>
        <div role="tablist" aria-label="Comparison" className="inline-flex rounded-[10px] bg-rule-soft p-[3px]">
          {([['regions', 'Regions'], ['circles', 'Crop-map circles']] as const).map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
                    className={`h-9 rounded-[8px] px-4 text-sm ${tab === k ? 'bg-card font-semibold text-ink shadow-card' : 'text-ink-2 hover:text-ink'}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {tab === 'circles' ? <CircleCompare /> : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-[13px] text-ink-2">
              Crop
              <select value={crop} onChange={(e) => setCrop(e.target.value)}
                      className="h-9 rounded-lg border border-rule-strong bg-card px-2.5 text-[13px] text-ink">
                <option value="">All crops</option>
                {(data?.crops ?? []).map((c) => (
                  <option key={c.name} value={c.name}>{c.name} ({c.farms + c.plots})</option>
                ))}
              </select>
            </label>
            <div role="tablist" aria-label="Lens" className="inline-flex rounded-[9px] bg-rule-soft p-[3px]">
              {([['health', 'Crop health'], ['progress', 'Season progress'], ['credit', 'Credit']] as const)
                .filter(([k]) => k !== 'credit' || hasCredit)
                .map(([k, label]) => (
                  <button key={k} type="button" role="tab" aria-selected={lens === k} onClick={() => setLens(k)}
                          className={`h-8 rounded-[7px] px-3 text-xs ${lens === k ? 'bg-card font-semibold text-ink shadow-card' : 'text-ink-2 hover:text-ink'}`}>
                    {label}
                  </button>
                ))}
            </div>
            {(scope.state || scope.district) && (
              <button type="button" className="text-xs text-accent hover:underline"
                      onClick={() => (scope.district ? scope.setDistrict(null) : scope.setState(null))}>
                ↑ Up to {scope.district ? `districts of ${scope.state?.name}` : 'all states'}
              </button>
            )}
            <span className="ml-auto text-xs text-ink-muted">
              {crop ? `Only ${crop} farms` : 'All crops mixed: pick a crop to compare like with like'}
            </span>
          </div>

          {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}
          {data?.sources.farm && !hasFarm && (
            <p className="rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">Farm Monitoring data is unavailable: {data.sources.farm.error}</p>
          )}

          <section aria-label="Scope totals" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(160px,1fr))]">
            <Stat label={`${data ? levelNoun(data.level) : 'Region'}s`} value={data ? String(regions.length) : '–'} hint={scope.label} />
            {lens !== 'credit' ? (
              <>
                <Stat label="Farms" value={total?.farm ? String(total.farm.farms) : '–'}
                      hint={total?.farm ? `${total.farm.monitored} monitored · ${total.farm.area_ha.toFixed(1)} ha` : undefined} />
                <Stat label="Under stress" value={stressedPct(total?.farm ?? null) != null ? `${stressedPct(total!.farm!)}%` : '–'}
                      hint={total?.farm ? `of ${total.farm.scored} scored farms` : undefined} tone={(stressedPct(total?.farm ?? null) ?? 0) >= 30 ? 'bad' : undefined} />
                <Stat label="Risk windows open" value={total?.farm ? String(total.farm.risk_open) : '–'}
                      hint={total?.farm ? `on ${total.farm.farms_at_risk} farms` : undefined} tone={total?.farm?.risk_open ? 'warn' : undefined} />
                <Stat label="Harvest next 30 days" value={total?.farm ? String(total.farm.harvest_30d) : '–'}
                      hint={total?.farm?.das_median != null ? `median day ${total.farm.das_median} after sowing` : undefined} />
              </>
            ) : (
              <>
                <Stat label="Farmers" value={total?.credit ? String(total.credit.farmers) : '–'}
                      hint={total?.credit ? `${total.credit.assessed} assessed · ${total.credit.plots} plots` : undefined} />
                <Stat label="Average KBS" value={total?.credit?.avg_index != null ? String(toKbsScore(total.credit.avg_index)) : '–'}
                      hint={bandForIndex(total?.credit?.avg_index)?.name ?? 'no scores yet'} color={bandForIndex(total?.credit?.avg_index)?.ink} />
                <Stat label="Weak plots" value={weakPct(total?.credit ?? null) != null ? `${weakPct(total!.credit!)}%` : '–'}
                      hint={total?.credit ? `${total.credit.weak_plots} of ${total.credit.scored_plots} scored plots` : undefined} />
              </>
            )}
          </section>

          {chosen.length >= 2 && data && (
            <ComparePanel regions={chosen} total={data.total} lens={lens} onClear={() => setPicked([])} />
          )}

          <section aria-label="Regions" className="flex min-w-0 flex-col rounded-[14px] border border-rule bg-card">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-rule-soft px-4 py-3">
              <p className="text-[13px] text-ink-2">
                Tick up to {MAX_PICK} {data ? levelNoun(data.level).toLowerCase() : 'region'}s to compare side by side
                {canDrill ? '; click a name to look inside it' : ''}.
              </p>
              <LensLegend lens={lens} stageOrder={stageOrder} stageColor={stageColor} />
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] border-collapse text-[13px]">
                <thead>
                  <tr className="label-mono text-left text-[10px]">
                    <th className="w-10 border-b border-rule px-4 py-2.5" />
                    <th className="border-b border-rule px-3 py-2.5 font-medium">{data ? levelNoun(data.level) : 'Region'}</th>
                    {lens === 'health' && <>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Farms</th>
                      <th className="w-[30%] border-b border-rule px-3 py-2.5 font-medium">Crop health</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Under stress</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Risk windows</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">No clear image 15 d+</th>
                    </>}
                    {lens === 'progress' && <>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Farms</th>
                      <th className="w-[36%] border-b border-rule px-3 py-2.5 font-medium">Stage mix</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Median day after sowing</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Harvest ≤ 30 d</th>
                    </>}
                    {lens === 'credit' && <>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Farmers</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Average KBS</th>
                      <th className="w-[30%] border-b border-rule px-3 py-2.5 font-medium">KBS bands</th>
                      <th className="border-b border-rule px-3 py-2.5 font-medium">Weak plots</th>
                    </>}
                  </tr>
                </thead>
                <tbody>
                  {busy && !data ? (
                    <tr><td colSpan={7} className="px-4 py-10 text-center text-ink-muted">Rolling up the regions…</td></tr>
                  ) : regions.length === 0 ? (
                    <tr><td colSpan={7} className="px-4 py-10 text-center text-ink-2">
                      Nothing in {scope.label}{crop ? ` for ${crop}` : ''} yet.{' '}
                      <Link href="/farm-monitoring?register=1" className="text-accent hover:underline">Register farms</Link> to start comparing regions.
                    </td></tr>
                  ) : regions.map((r) => {
                    const on = picked.includes(r.key);
                    const f = r.farm;
                    const c = r.credit;
                    const st = stressedPct(f);
                    const tst = stressedPct(total?.farm ?? null);
                    return (
                      <tr key={r.key} className={`border-b border-rule-soft ${on ? 'bg-ok-bg/50' : 'hover:bg-paper-raised'} ${busy ? 'opacity-60' : ''}`}>
                        <td className="px-4 py-3">
                          <input type="checkbox" checked={on} onChange={() => toggle(r.key)} aria-label={`Compare ${r.name}`}
                                 disabled={!on && picked.length >= MAX_PICK} className="h-4 w-4 accent-[#1D6B45]" />
                        </td>
                        <td className="px-3 py-3">
                          {canDrill && r.name !== 'Unknown' ? (
                            <button type="button" onClick={() => drill(r)} className="text-left font-semibold text-ink hover:underline">{r.name} →</button>
                          ) : <span className="font-semibold text-ink">{r.name}</span>}
                          {r.parent && <div className="mt-0.5 text-xs text-ink-muted">{r.parent}</div>}
                        </td>
                        {lens === 'health' && <>
                          <td className="px-3 py-3 tabular text-ink-2">
                            {f?.farms ?? 0}
                            <div className="mt-0.5 text-xs text-ink-muted">{f ? `${f.area_ha.toFixed(1)} ha` : '—'}</div>
                          </td>
                          <td className="px-3 py-3">
                            {f && f.farms ? (
                              <StackBar parts={[
                                ...HEALTH.map((h) => ({ label: h.label, n: f.health[h.key], color: h.color })),
                                { label: 'No score (small plot, not yet compared or not monitored)', n: f.farms - f.scored, color: NO_SCORE },
                              ]} />
                            ) : <span className="text-ink-muted">—</span>}
                          </td>
                          <td className="px-3 py-3 tabular">
                            {st == null ? <span className="text-ink-muted">—</span> : (
                              <>
                                <span className={`font-display text-[16px] font-semibold ${st >= 30 ? 'text-bad' : 'text-ink'}`}>{st}%</span>
                                {tst != null && regions.length > 1 && <Delta v={st - tst} unit=" pts" worseIfUp />}
                              </>
                            )}
                          </td>
                          <td className="px-3 py-3 tabular">
                            <span className={f?.risk_open ? 'font-semibold text-bad' : 'text-ink-2'}>{f?.risk_open ? `${f.risk_open} open` : 'None open'}</span>
                            {f && f.farms_at_risk > 0 && <div className="mt-0.5 text-xs text-ink-muted">on {f.farms_at_risk} of {f.farms} farms</div>}
                          </td>
                          <td className={`px-3 py-3 tabular ${f?.stale ? 'text-warn' : 'text-ink-muted'}`}>{f ? f.stale : '—'}</td>
                        </>}
                        {lens === 'progress' && <>
                          <td className="px-3 py-3 tabular text-ink-2">{f?.farms ?? 0}</td>
                          <td className="px-3 py-3">
                            {f && Object.keys(f.stages).length ? (
                              <StackBar parts={stageOrder.filter((s) => f.stages[s]).map((s) => ({ label: sentence(s), n: f.stages[s], color: stageColor(s) }))} />
                            ) : <span className="text-xs text-ink-muted">No stage yet</span>}
                          </td>
                          <td className="px-3 py-3 tabular">
                            {f?.das_median != null ? (
                              <>
                                <span className="font-display text-[16px] font-semibold text-ink">{f.das_median}</span>
                                {total?.farm?.das_median != null && regions.length > 1 && <Delta v={f.das_median - total.farm.das_median} unit=" d" />}
                              </>
                            ) : <span className="text-ink-muted">—</span>}
                          </td>
                          <td className="px-3 py-3 tabular text-ink-2">{f?.harvest_30d ?? 0}</td>
                        </>}
                        {lens === 'credit' && <>
                          <td className="px-3 py-3 tabular text-ink-2">
                            {c?.farmers ?? 0}
                            <div className="mt-0.5 text-xs text-ink-muted">{c ? `${c.assessed} assessed` : '—'}</div>
                          </td>
                          <td className="px-3 py-3"><KbsChip index={c?.avg_index ?? null} /></td>
                          <td className="px-3 py-3">
                            {c && c.farmers ? (
                              <StackBar parts={[
                                ...[...KBS_BANDS].reverse().map((b) => ({ label: b.name, n: c.bands[b.id], color: b.color })),
                                { label: 'Not scored', n: c.farmers - c.scored, color: NO_BAND.color },
                              ]} />
                            ) : <span className="text-ink-muted">—</span>}
                          </td>
                          <td className="px-3 py-3 tabular">
                            {weakPct(c) == null ? <span className="text-ink-muted">—</span>
                              : <span className={(weakPct(c) ?? 0) >= 30 ? 'font-semibold text-bad' : 'text-ink'}>{weakPct(c)}%</span>}
                            {c && c.scored_plots > 0 && <div className="mt-0.5 text-xs text-ink-muted">{c.weak_plots} of {c.scored_plots}</div>}
                          </td>
                        </>}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="border-t border-rule-soft px-4 py-3 text-xs leading-relaxed text-ink-muted">
              {lens === 'credit'
                ? 'KBS is the risk index on a 300–900 display scale, not a rupee limit. Region averages weight farmers by area.'
                : 'Health compares each farm with same-crop farms nearby; small plots get village context only and no score. Risk windows are stage × weather conditions that favour a pest or disease, not detections.'}
              {data ? ` As of ${data.as_of}.` : ''}
            </p>
          </section>
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ parts */

function Stat({ label, value, hint, tone, color }: { label: string; value: string; hint?: string; tone?: 'warn' | 'bad'; color?: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-rule bg-card px-4 py-3.5">
      <span className="label-mono">{label}</span>
      <span className={`font-display tabular text-[26px] font-semibold leading-tight ${tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-accent-gold' : 'text-ink'}`}
            style={color ? { color } : undefined}>{value}</span>
      {hint && <span className="text-xs text-ink-muted">{hint}</span>}
    </div>
  );
}

function StackBar({ parts }: { parts: Array<{ label: string; n: number; color: string }> }) {
  const shown = parts.filter((p) => p.n > 0);
  const total = shown.reduce((s, p) => s + p.n, 0);
  if (!total) return <span className="text-ink-muted">—</span>;
  return (
    <div className="flex h-3.5 w-full overflow-hidden rounded-full bg-rule-soft" role="img"
         aria-label={shown.map((p) => `${p.label} ${p.n}`).join(', ')}>
      {shown.map((p) => (
        <span key={p.label} title={`${p.label}: ${p.n} (${Math.round((p.n / total) * 100)}%)`}
              className="h-full border-r border-card last:border-r-0" style={{ width: `${(p.n / total) * 100}%`, background: p.color }} />
      ))}
    </div>
  );
}

function Delta({ v, unit, worseIfUp }: { v: number; unit: string; worseIfUp?: boolean }) {
  if (!v) return <span className="ml-1.5 text-[11px] text-ink-muted">= avg</span>;
  const bad = worseIfUp ? v > 0 : false;
  return (
    <span className={`ml-1.5 text-[11px] ${bad ? 'text-bad' : worseIfUp ? 'text-ok' : 'text-ink-muted'}`} title="Against the whole scope">
      {v > 0 ? '+' : ''}{v}{unit}
    </span>
  );
}

function KbsChip({ index }: { index: number | null }) {
  const b = bandForIndex(index);
  if (!b) return <span className="text-xs text-ink-muted">No scores</span>;
  return (
    <span className="flex items-center gap-2">
      <span className="font-display tabular text-[16px] font-semibold" style={{ color: b.ink }}>{toKbsScore(index)}</span>
      <span className="rounded-full border px-2 py-0.5 text-[11px] font-semibold" style={bandChipStyle(b)}>{b.name}</span>
    </span>
  );
}

function LensLegend({ lens, stageOrder, stageColor }: { lens: Lens; stageOrder: string[]; stageColor: (s: string) => string }) {
  const items = lens === 'health'
    ? [...HEALTH.map((h) => [h.label, h.color] as const), ['No score', NO_SCORE] as const]
    : lens === 'progress'
      ? stageOrder.map((s) => [sentence(s), stageColor(s)] as const)
      : [...[...KBS_BANDS].reverse().map((b) => [b.name, b.color] as const), ['Not scored', NO_BAND.color] as const];
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {items.map(([label, color]) => (
        <span key={label} className="flex items-center gap-1.5 text-[11px] text-ink-2">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />{label}
        </span>
      ))}
    </div>
  );
}

/** Picked regions side by side: one row per measure, a bar per region, the scope average as a tick. */
function ComparePanel({ regions, total, lens, onClear }: {
  regions: RegionRow[];
  total: RegionCompare['total'];
  lens: Lens;
  onClear: () => void;
}) {
  type Measure = { label: string; get: (r: { farm: FarmAgg | null; credit: CreditAgg | null }) => number | null; fmt: (v: number) => string; worseIfUp?: boolean; max?: number };
  const measures: Measure[] = lens === 'credit'
    ? [
      { label: 'Average KBS', get: (r) => (r.credit?.avg_index != null ? toKbsScore(r.credit.avg_index) : null), fmt: String, max: 900 },
      { label: 'Weak plots', get: (r) => weakPct(r.credit), fmt: (v) => `${v}%`, worseIfUp: true, max: 100 },
      { label: 'Assessed farmers', get: (r) => (r.credit ? pct(r.credit.assessed, r.credit.farmers) : null), fmt: (v) => `${v}%`, max: 100 },
      { label: 'Farmers', get: (r) => r.credit?.farmers ?? null, fmt: String },
    ]
    : [
      { label: 'Under stress', get: (r) => stressedPct(r.farm), fmt: (v) => `${v}%`, worseIfUp: true, max: 100 },
      { label: 'Farms with an open risk window', get: (r) => (r.farm ? pct(r.farm.farms_at_risk, r.farm.farms) : null), fmt: (v) => `${v}%`, worseIfUp: true, max: 100 },
      { label: 'Median day after sowing', get: (r) => r.farm?.das_median ?? null, fmt: (v) => `${v} d` },
      { label: 'Harvest in 30 days', get: (r) => (r.farm ? pct(r.farm.harvest_30d, r.farm.farms) : null), fmt: (v) => `${v}%`, max: 100 },
      { label: 'Farms', get: (r) => r.farm?.farms ?? null, fmt: String },
    ];
  const COLORS = ['#1D6B45', '#2F6FDE', '#D9761E', '#7A3E9D'];

  return (
    <section aria-label="Side by side" className="rounded-[14px] border border-rule bg-card p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="font-display text-[17px] font-semibold text-ink">Side by side</h2>
          {regions.map((r, i) => (
            <span key={r.key} className="flex items-center gap-1.5 text-[13px] text-ink">
              <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: COLORS[i] }} />{r.name}
            </span>
          ))}
          <span className="flex items-center gap-1.5 text-[12px] text-ink-muted">
            <span className="inline-block h-3 w-0.5 bg-ink" />whole scope
          </span>
        </div>
        <button type="button" onClick={onClear} className="text-xs text-accent hover:underline">Clear</button>
      </div>
      <div className="grid gap-x-8 gap-y-4 md:grid-cols-2">
        {measures.map((m) => {
          const vals = regions.map((r) => m.get(r));
          const avg = m.get(total);
          const max = m.max ?? Math.max(1, ...vals.map((v) => v ?? 0), avg ?? 0);
          const known = vals.filter((v): v is number => v != null);
          const best = known.length > 1 ? (m.worseIfUp ? Math.min(...known) : null) : null;
          return (
            <div key={m.label}>
              <p className="label-mono mb-1.5">{m.label}</p>
              <div className="flex flex-col gap-1.5">
                {regions.map((r, i) => {
                  const v = vals[i];
                  return (
                    <div key={r.key} className="grid grid-cols-[1fr_64px] items-center gap-2">
                      <div className="relative h-3 rounded-full bg-rule-soft">
                        {v != null && <span className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${Math.min(100, (v / max) * 100)}%`, background: COLORS[i] }} />}
                        {avg != null && <span className="absolute -top-0.5 h-4 w-0.5 bg-ink" style={{ left: `${Math.min(100, (avg / max) * 100)}%` }} />}
                      </div>
                      <span className={`text-right font-mono text-[12px] tabular ${v != null && v === best ? 'font-semibold text-ok' : 'text-ink'}`}>
                        {v == null ? '—' : m.fmt(v)}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
