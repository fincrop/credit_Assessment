'use client';

/**
 * Credit Assessment › Portfolio.
 *
 * Every farmer of this client in the top-bar location scope: KPIs, how the
 * scored book splits across the KBS bands, where it sits (state → district),
 * and one table that switches between farmers and their individual plots, so
 * a lender sees a weak plot inside an otherwise good holding.
 */

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '../../components/providers/AuthProvider';
import { useScope } from '../../components/shell/ScopeProvider';
import { farmerLocationParts, pipelineIdOf, type FarmerListItem, type FarmerPlotSummary } from '../../lib/farmerLocation';
import { farmerAssessHref, farmerResultsHref } from '../../lib/farmerRoutes';
import { INDIA_STATES } from '../../lib/india_lgd_data';
import { KBS_BANDS, NO_BAND, bandChipStyle, bandForIndex, toKbsScore, type KbsBand, type KbsBandId } from '../../lib/kbsScore';

type View = 'farmers' | 'plots';
type BandFilter = 'all' | KbsBandId | 'unscored';

const BTN_PRIMARY = 'inline-flex h-10 items-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover';
const BTN_SECONDARY = 'inline-flex h-10 items-center rounded-lg border border-rule-strong bg-card px-4 text-sm text-ink hover:border-ink-muted';

interface PlotRow {
  key: string;
  farmer: FarmerListItem;
  plot: FarmerPlotSummary;
  band: KbsBand | null;
}

function fmtHa(n: number): string {
  return `${n < 10 ? n.toFixed(2) : n.toFixed(1)} ha`;
}

function fmtDay(d: string | Date | null | undefined): string {
  if (!d) return '—';
  const t = new Date(d);
  return Number.isNaN(t.getTime()) ? '—' : t.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Plain-language reason a plot has no score. */
function skipLabel(reason: string | null | undefined): string {
  const r = String(reason || '');
  if (r.startsWith('not_agricultural')) return 'Not farmland';
  if (r.startsWith('insufficient_observation')) return 'Too few clear images';
  if (r.startsWith('error')) return 'Run failed';
  if (r) return 'Not scored';
  return 'Not assessed';
}

function plotArea(f: FarmerListItem): number {
  return (f.farms ?? []).reduce((s, p) => s + (typeof p.area_ha === 'number' ? p.area_ha : 0), 0);
}

export default function CreditPortfolioPage() {
  const { user } = useAuth();
  const scope = useScope();
  const router = useRouter();
  const [farmers, setFarmers] = useState<FarmerListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<View>('farmers');
  const [band, setBand] = useState<BandFilter>('all');
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    fetch('/api/farms', { credentials: 'include' })
      .then((r) => r.json().then((d) => ({ ok: r.ok, d })))
      .then(({ ok, d }) => {
        if (cancelled) return;
        if (!ok) throw new Error(d.error || 'Could not load farmers');
        setFarmers(Array.isArray(d.farmers) ? d.farmers : []);
      })
      .catch((e) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : 'Could not load farmers');
          setFarmers([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  const scoped = useMemo(
    () => (farmers ?? []).filter((f) => {
      const p = farmerLocationParts(f);
      return scope.inScope(p.state, p.district);
    }),
    [farmers, scope]
  );

  const plots: PlotRow[] = useMemo(
    () => scoped.flatMap((f) => (f.farms ?? []).map((p, i) => ({
      key: `${f._id}:${p.farm_id ?? i}`,
      farmer: f,
      plot: p,
      band: bandForIndex(p.index_score),
    }))),
    [scoped]
  );

  // ---- KPIs
  const assessed = scoped.filter((f) => f.has_assessment);
  const scoredFarmers = scoped.filter((f) => typeof f.index_score === 'number');
  const area = scoped.reduce((s, f) => s + plotArea(f), 0);
  // Area-weighted mean KBS of scored farmers: a 10 ha holding counts more than a 1 ha one.
  const avgKbs = (() => {
    let w = 0, sum = 0;
    for (const f of scoredFarmers) {
      const a = plotArea(f) || 1;
      w += a;
      sum += a * (f.index_score as number);
    }
    return w ? toKbsScore(sum / w) : null;
  })();
  const avgBand = avgKbs != null ? bandForIndex(((avgKbs - 300) / 600) * 100) : null;
  const scoredPlots = plots.filter((p) => typeof p.plot.index_score === 'number');
  const weakPlots = scoredPlots.filter((p) => p.band && (p.band.id === 'poor' || p.band.id === 'fair'));

  // ---- band split (farmers)
  const bandCounts = useMemo(() => {
    const out: Record<string, number> = { unscored: 0 };
    for (const b of KBS_BANDS) out[b.id] = 0;
    for (const f of scoped) {
      const b = bandForIndex(f.index_score);
      out[b ? b.id : 'unscored'] += 1;
    }
    return out;
  }, [scoped]);

  // ---- location split: states, or districts once a state is in scope
  const byPlace = useMemo(() => {
    const m = new Map<string, { name: string; code: string | null; farmers: number; scored: number; sum: number }>();
    for (const f of scoped) {
      const parts = farmerLocationParts(f);
      const name = (scope.state ? parts.district : parts.state) || 'Unknown';
      const code = scope.state
        ? (f.location?.district?.lgd_code ?? null)
        : (f.location?.state?.lgd_code ?? INDIA_STATES.find((s) => s.name.toLowerCase() === name.toLowerCase())?.lgd_code ?? null);
      const row = m.get(name) ?? { name, code: code ? String(code) : null, farmers: 0, scored: 0, sum: 0 };
      row.farmers += 1;
      if (typeof f.index_score === 'number') {
        row.scored += 1;
        row.sum += f.index_score;
      }
      m.set(name, row);
    }
    return [...m.values()].sort((a, b) => b.farmers - a.farmers);
  }, [scoped, scope.state]);
  const maxPlace = Math.max(1, ...byPlace.map((r) => r.farmers));

  // ---- table rows
  const q = query.trim().toLowerCase();
  const bandMatch = (b: KbsBand | null) => band === 'all' || (band === 'unscored' ? !b : b?.id === band);
  const farmerRows = scoped
    .filter((f) => bandMatch(bandForIndex(f.index_score)))
    .filter((f) => !q || [f.farmer_name, pipelineIdOf(f), farmerLocationParts(f).village, farmerLocationParts(f).district]
      .some((v) => v && String(v).toLowerCase().includes(q)))
    .sort((a, b) => (a.index_score ?? 101) - (b.index_score ?? 101));
  const plotRows = plots
    .filter((p) => bandMatch(p.band))
    .filter((p) => !q || [p.plot.farm_name, p.plot.primary_crop, p.farmer.farmer_name, farmerLocationParts(p.farmer).village]
      .some((v) => v && String(v).toLowerCase().includes(q)))
    .sort((a, b) => (a.plot.index_score ?? 101) - (b.plot.index_score ?? 101));

  return (
    <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-5 px-4 py-6 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">Credit Assessment · {scope.label}</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">Portfolio</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/farmer" className={BTN_SECONDARY}>Add farmer manually</Link>
          <Link href="/dashboard" className={BTN_PRIMARY}>New assessment</Link>
        </div>
      </div>

      {error && <p className="rounded-lg border border-bad/20 bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}

      <section aria-label="Summary" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
        <Stat label="Farmers" value={farmers ? String(scoped.length) : '–'} hint={`${plots.length} plots${area > 0 ? ` · ${fmtHa(area)}` : ''}`} />
        <Stat label="Assessed" value={farmers ? String(assessed.length) : '–'} hint={`${scoped.length - assessed.length} waiting`} />
        <Stat label="Average KBS" value={avgKbs != null ? String(avgKbs) : '–'} valueColor={avgBand?.ink}
              hint={avgBand ? `${avgBand.name} · area-weighted` : 'no scored farmers yet'} />
        <Stat label="Plots scored" value={farmers ? String(scoredPlots.length) : '–'}
              hint={`${plots.length - scoredPlots.length} without a score`} />
        <Stat label="Weak plots" value={farmers ? String(weakPlots.length) : '–'} valueColor={weakPlots.length ? '#9A2E1F' : undefined}
              hint="Fair or Poor, inside any holding" />
      </section>

      <div className="grid gap-4 lg:grid-cols-[1.2fr_1fr]">
        <section aria-label="KBS bands" className="rounded-[14px] border border-rule bg-card p-5">
          <div className="mb-3 flex items-baseline justify-between gap-2">
            <h2 className="font-display text-[17px] font-semibold text-ink">Book by KBS band</h2>
            <span className="label-mono">{scoredFarmers.length} scored farmers</span>
          </div>
          {scoped.length === 0 ? (
            <p className="text-sm text-ink-muted">No farmers in {scope.label} yet.</p>
          ) : (
            <>
              <div className="flex h-4 w-full overflow-hidden rounded-full bg-rule-soft" role="img"
                   aria-label={KBS_BANDS.map((b) => `${b.name} ${bandCounts[b.id]}`).join(', ') + `, not scored ${bandCounts.unscored}`}>
                {[...KBS_BANDS].reverse().map((b) => bandCounts[b.id] > 0 && (
                  <span key={b.id} style={{ width: `${(bandCounts[b.id] / scoped.length) * 100}%`, background: b.color }} className="h-full border-r-2 border-card last:border-r-0" />
                ))}
                {bandCounts.unscored > 0 && (
                  <span style={{ width: `${(bandCounts.unscored / scoped.length) * 100}%`, background: NO_BAND.color, opacity: 0.45 }} className="h-full" />
                )}
              </div>
              <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
                {[...KBS_BANDS].reverse().map((b) => (
                  <button key={b.id} type="button" onClick={() => setBand(band === b.id ? 'all' : b.id)} aria-pressed={band === b.id}
                          className={`flex flex-col items-start rounded-[10px] border px-3 py-2 text-left transition ${band === b.id ? 'border-ink' : 'border-rule hover:border-ink-muted'}`}>
                    <span className="flex items-center gap-1.5 text-xs font-semibold" style={{ color: b.ink }}>
                      <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: b.color }} />{b.name}
                    </span>
                    <span className="font-display tabular text-[22px] font-semibold text-ink">{bandCounts[b.id]}</span>
                    <span className="font-mono text-[10px] text-ink-muted">{b.min}–{b.max} · {b.riskLabel} risk</span>
                  </button>
                ))}
                <button type="button" onClick={() => setBand(band === 'unscored' ? 'all' : 'unscored')} aria-pressed={band === 'unscored'}
                        className={`flex flex-col items-start rounded-[10px] border px-3 py-2 text-left transition ${band === 'unscored' ? 'border-ink' : 'border-rule hover:border-ink-muted'}`}>
                  <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-2">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: NO_BAND.color }} />Not scored
                  </span>
                  <span className="font-display tabular text-[22px] font-semibold text-ink">{bandCounts.unscored}</span>
                  <span className="font-mono text-[10px] text-ink-muted">waiting or refused</span>
                </button>
              </div>
            </>
          )}
        </section>

        <section aria-label="By location" className="rounded-[14px] border border-rule bg-card p-5">
          <div className="mb-3 flex items-baseline justify-between gap-2">
            <h2 className="font-display text-[17px] font-semibold text-ink">{scope.state ? `Districts of ${scope.state.name}` : 'By state'}</h2>
            {scope.state && (
              <button type="button" className="text-xs text-accent hover:underline" onClick={() => scope.setState(null)}>All states</button>
            )}
          </div>
          {byPlace.length === 0 ? (
            <p className="text-sm text-ink-muted">Nothing to show.</p>
          ) : (
            <ul className="flex max-h-[220px] flex-col gap-2 overflow-y-auto pr-1">
              {byPlace.map((r) => {
                const avg = r.scored ? r.sum / r.scored : null;
                const b = bandForIndex(avg);
                const canDrill = !!r.code && !scope.district;
                return (
                  <li key={r.name}>
                    <button type="button" disabled={!canDrill}
                            onClick={() => {
                              if (!r.code) return;
                              if (scope.state) scope.setDistrict({ code: r.code, name: r.name });
                              else scope.setState({ code: r.code, name: r.name });
                            }}
                            className="grid w-full grid-cols-[minmax(90px,1fr)_2fr_auto] items-center gap-3 rounded-md px-1 py-1 text-left text-[13px] hover:bg-paper-raised disabled:hover:bg-transparent">
                      <span className="truncate text-ink">{r.name}</span>
                      <span className="h-2.5 overflow-hidden rounded-full bg-rule-soft">
                        <span className="block h-full rounded-full bg-accent" style={{ width: `${(r.farmers / maxPlace) * 100}%` }} />
                      </span>
                      <span className="flex items-center gap-2 tabular">
                        <span className="text-ink-2">{r.farmers}</span>
                        {b ? (
                          <span className="rounded-full border px-1.5 text-[11px] font-semibold" style={bandChipStyle(b)}>
                            {toKbsScore(avg)} {b.name}
                          </span>
                        ) : <span className="text-[11px] text-ink-muted">no score</span>}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>

      <section aria-label="Farmers and plots" className="flex min-w-0 flex-col rounded-[14px] border border-rule bg-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-rule-soft px-4 py-3">
          <div role="tablist" aria-label="Rows" className="inline-flex rounded-[9px] bg-rule-soft p-[3px]">
            {([['farmers', `Farmers · ${scoped.length}`], ['plots', `Plots · ${plots.length}`]] as const).map(([k, label]) => (
              <button key={k} type="button" role="tab" aria-selected={view === k} onClick={() => setView(k)}
                      className={`h-8 rounded-[7px] px-3 text-xs ${view === k ? 'bg-card font-semibold text-ink shadow-card' : 'text-ink-2 hover:text-ink'}`}>
                {label}
              </button>
            ))}
          </div>
          {band !== 'all' && (
            <button type="button" onClick={() => setBand('all')} className="h-8 rounded-full border border-ink bg-ink px-3 text-xs text-white">
              {band === 'unscored' ? 'Not scored' : KBS_BANDS.find((b) => b.id === band)?.name} ✕
            </button>
          )}
          <span className="text-xs text-ink-muted">Weakest first</span>
          <label className="ml-auto flex h-9 min-w-[200px] flex-1 items-center rounded-lg border border-rule-strong bg-paper-raised px-3 sm:flex-none">
            <span className="sr-only">Search</span>
            <input type="search" value={query} onChange={(e) => setQuery(e.target.value)}
                   placeholder={view === 'farmers' ? 'Search farmer, ID or village' : 'Search plot, crop or farmer'}
                   className="w-full bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-muted" />
          </label>
        </div>

        <div className="max-h-[640px] overflow-auto">
          {farmers === null ? (
            <p className="px-4 py-10 text-center text-sm text-ink-muted">Loading the portfolio…</p>
          ) : view === 'farmers' ? (
            <table className="w-full min-w-[760px] border-collapse text-[13px]">
              <thead className="sticky top-0 z-[1] bg-card">
                <tr className="label-mono text-left text-[10px]">
                  <th className="border-b border-rule px-4 py-2.5 font-medium">Farmer</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Plots</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">KBS</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Plot spread</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Last assessed</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium" />
                </tr>
              </thead>
              <tbody>
                {farmerRows.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-10 text-center text-ink-2">
                    {scoped.length === 0 ? <>No farmers in {scope.label}. <Link href="/dashboard" className="text-accent hover:underline">Start an assessment</Link>.</> : 'No farmers match.'}
                  </td></tr>
                ) : farmerRows.map((f) => {
                  const pid = pipelineIdOf(f);
                  const parts = farmerLocationParts(f);
                  const a = plotArea(f);
                  return (
                    <tr key={f._id} onClick={(e) => { if (!(e.target as HTMLElement).closest('a,button')) router.push(f.has_assessment ? farmerResultsHref(pid) : farmerAssessHref(pid)); }}
                        className="cursor-pointer border-b border-rule-soft hover:bg-paper-raised">
                      <td className="px-4 py-3">
                        <span className="font-semibold text-ink">{f.farmer_name || 'Unnamed farmer'}</span>
                        <div className="mt-0.5 text-xs text-ink-muted">
                          {[parts.village, parts.district, parts.state].filter(Boolean).join(', ') || '—'} · <span className="font-mono">{pid}</span>
                        </div>
                      </td>
                      <td className="px-3 py-3 text-ink-2">
                        {(f.farms ?? []).length}
                        <div className="mt-0.5 text-xs text-ink-muted">{a > 0 ? fmtHa(a) : '—'}</div>
                      </td>
                      <td className="px-3 py-3"><ScoreCell index={f.index_score} /></td>
                      <td className="px-3 py-3"><PlotSpread farms={f.farms ?? []} /></td>
                      <td className="px-3 py-3 text-ink-2">{f.has_assessment ? fmtDay(f.latest_assessment_date) : <span className="text-warn">Waiting</span>}</td>
                      <td className="px-3 py-3 text-right">
                        <div className="flex justify-end gap-1.5">
                          {f.has_assessment && <Link href={`/report/${encodeURIComponent(pid)}`} className="rounded-md border border-rule-strong px-2.5 py-1 text-xs text-ink hover:border-ink-muted">Report</Link>}
                          <Link href={farmerAssessHref(pid)} className="rounded-md bg-ink px-2.5 py-1 text-xs font-semibold text-white hover:bg-shell-3">
                            {f.has_assessment ? 'Re-assess' : 'Assess'}
                          </Link>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <table className="w-full min-w-[760px] border-collapse text-[13px]">
              <thead className="sticky top-0 z-[1] bg-card">
                <tr className="label-mono text-left text-[10px]">
                  <th className="border-b border-rule px-4 py-2.5 font-medium">Plot</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Farmer</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Crop · area</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Plot KBS</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">vs farmer</th>
                </tr>
              </thead>
              <tbody>
                {plotRows.length === 0 ? (
                  <tr><td colSpan={5} className="px-4 py-10 text-center text-ink-2">No plots match.</td></tr>
                ) : plotRows.map(({ key, farmer: f, plot: p }) => {
                  const pid = pipelineIdOf(f);
                  const diff = typeof p.index_score === 'number' && typeof f.index_score === 'number'
                    ? (toKbsScore(p.index_score) ?? 0) - (toKbsScore(f.index_score) ?? 0) : null;
                  return (
                    <tr key={key} onClick={() => router.push(farmerResultsHref(pid))}
                        className="cursor-pointer border-b border-rule-soft hover:bg-paper-raised">
                      <td className="px-4 py-3">
                        <span className="font-semibold text-ink">{p.farm_name || p.farm_id || 'Plot'}</span>
                        <div className="mt-0.5 font-mono text-[11px] text-ink-muted">{p.farm_id}</div>
                      </td>
                      <td className="px-3 py-3 text-ink-2">
                        {f.farmer_name || 'Unnamed farmer'}
                        <div className="mt-0.5 text-xs text-ink-muted">{farmerLocationParts(f).village || farmerLocationParts(f).district || '—'}</div>
                      </td>
                      <td className="px-3 py-3 text-ink-2">
                        {p.primary_crop || '—'}
                        <div className="mt-0.5 text-xs text-ink-muted">{typeof p.area_ha === 'number' ? fmtHa(p.area_ha) : '—'}</div>
                      </td>
                      <td className="px-3 py-3">
                        {typeof p.index_score === 'number'
                          ? <ScoreCell index={p.index_score} gate={p.confidence_gate} />
                          : <span className={`text-xs ${p.skipped_reason?.startsWith('error') ? 'text-bad' : 'text-ink-muted'}`}>{skipLabel(p.skipped_reason)}</span>}
                      </td>
                      <td className="px-3 py-3 tabular">
                        {diff == null ? <span className="text-ink-muted">—</span>
                          : <span className={diff <= -60 ? 'font-semibold text-bad' : diff >= 60 ? 'text-ok' : 'text-ink-2'}>{diff > 0 ? '+' : ''}{diff}</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        <p className="border-t border-rule-soft px-4 py-3 text-xs text-ink-muted">
          KBS 300–900 is the risk index on a display scale. It is not a rupee limit: limits wait for calibration on pilot repayments.
          Farmer KBS weights each plot by area and tenure.
        </p>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ parts */

function Stat({ label, value, hint, valueColor }: { label: string; value: string; hint?: string; valueColor?: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-rule bg-card px-4 py-3.5">
      <span className="label-mono">{label}</span>
      <span className="font-display tabular text-[26px] font-semibold leading-tight text-ink" style={valueColor ? { color: valueColor } : undefined}>{value}</span>
      {hint && <span className="text-xs text-ink-muted">{hint}</span>}
    </div>
  );
}

function ScoreCell({ index, gate }: { index: number | null | undefined; gate?: number | null }) {
  const b = bandForIndex(index);
  const kbs = toKbsScore(index);
  if (kbs == null || !b) return <span className="text-xs text-ink-muted">Not scored</span>;
  return (
    <span className="flex items-center gap-2">
      <span className="font-display tabular text-[17px] font-semibold" style={{ color: b.ink }}>{kbs}</span>
      <span className="rounded-full border px-2 py-0.5 text-[11px] font-semibold" style={bandChipStyle(b)}>{b.name}</span>
      {typeof gate === 'number' && gate < 0.95 && (
        <span className="text-[11px] text-ink-muted" title="Confidence gate: the score was reduced because the evidence is weaker">×{gate.toFixed(2)}</span>
      )}
    </span>
  );
}

/** One small bar per plot, coloured by band and labelled on hover: shows a weak plot inside a good holding. */
function PlotSpread({ farms }: { farms: FarmerPlotSummary[] }) {
  if (!farms.length) return <span className="text-ink-muted">—</span>;
  const scored = farms.filter((p) => typeof p.index_score === 'number').length;
  return (
    <span className="flex items-center gap-2">
      <span className="flex items-end gap-[3px]" aria-label={`${scored} of ${farms.length} plots scored`}>
        {farms.slice(0, 12).map((p, i) => {
          const b = bandForIndex(p.index_score);
          const h = typeof p.index_score === 'number' ? 6 + (p.index_score / 100) * 16 : 6;
          return (
            <span key={p.farm_id ?? i} className="w-[7px] rounded-[2px]"
                  title={`${p.farm_name || p.farm_id}: ${b ? `${toKbsScore(p.index_score)} ${b.name}` : skipLabel(p.skipped_reason)}`}
                  style={{ height: h, background: b ? b.color : NO_BAND.color, opacity: b ? 1 : 0.4 }} />
          );
        })}
      </span>
      <span className="text-xs text-ink-muted">{scored}/{farms.length}</span>
    </span>
  );
}
