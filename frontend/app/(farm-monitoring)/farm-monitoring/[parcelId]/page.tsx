'use client';

/**
 * Farm detail: one farm's season.
 *
 * Layout: header with status chips; the satellite map with the season
 * timeline (which picks the date for the whole page) beside a four-card field
 * brief (stage, health, risk windows, yield index); then canopy and weather on
 * one season axis, the pass log, farm details and the imagery archive.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useAuth } from '../../../components/providers/AuthProvider';
import { formatHa } from '../../../(classification-monitoring)/classification/types';
import { LineChart, SERIES, stageBands, type ChartMark } from '../../_components/charts';
import { ConditionPanel } from '../../_components/ConditionPanel';
import { FarmMapPanel, INDEX_OPTIONS, fmtValue } from '../../_components/FarmMapPanel';
import {
  BTN_PRIMARY, BTN_SECONDARY, Card, HealthPill, LOOK_STYLE, Pill, SCORED, Skeleton, SkeletonBlock, StatusBadge, daysBetween,
  fmtDate, latestScored, nutrientStatus, sentenceCase, todayIso,
} from '../../_components/ui';
import { WeatherPanel } from '../../_components/WeatherPanel';
import { fmApi, postJson } from '../../_lib/api';
import {
  PIXEL_CLASS_LABELS,
  SOWING_DATE_LABELS,
  type FarmDashboard,
  type Frame,
  type RasterLegend,
  type ParcelView,
  type RunStatus,
} from '../../_lib/types';

const PEST_TYPES = ['pest_risk_window', 'disease_risk_window'];

export default function FarmDashboardPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const { parcelId } = useParams<{ parcelId: string }>();

  const [farm, setFarm] = useState<ParcelView | null>(null);
  const [dash, setDash] = useState<FarmDashboard | null>(null);
  const [dashLoading, setDashLoading] = useState(true);
  const [run, setRun] = useState<RunStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [product, setProduct] = useState('ndvi');
  const [date, setDate] = useState<string | null>(null);

  useEffect(() => {
    if (!loading && !user) router.replace(`/login?callbackUrl=/farm-monitoring/${parcelId}`);
  }, [loading, user, router, parcelId]);

  const loadDashboard = useCallback(async () => {
    try {
      const d = await fmApi<FarmDashboard>(`parcels/${parcelId}/dashboard`);
      setDash(d);
      setFarm(d.farm);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load the monitoring results');
    } finally {
      setDashLoading(false);
    }
  }, [parcelId]);

  // The farm record is small and comes first; the season data fills in when it arrives.
  useEffect(() => {
    if (!user) return;
    void fmApi<ParcelView>(`parcels/${parcelId}`)
      .then((f) => setFarm((cur) => cur ?? f))
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the farm'));
    void loadDashboard();
    const fromUrl = new URLSearchParams(window.location.search).get('run');
    const pick = fromUrl
      ? fmApi<RunStatus>(`runs/${encodeURIComponent(fromUrl)}`).catch(() => null)
      : fmApi<{ run: RunStatus | null }>(`runs?parcel_id=${parcelId}`).then((r) => r.run).catch(() => null);
    void pick.then(setRun);
  }, [user, parcelId, loadDashboard]);

  const runActive = run?.status === 'queued' || run?.status === 'running';
  useEffect(() => {
    if (!run || !runActive) return;
    const t = setInterval(async () => {
      try {
        const r = await fmApi<RunStatus>(`runs/${encodeURIComponent(run.run_id)}`);
        setRun(r);
        if (r.status === 'done' || r.status === 'failed') void loadDashboard();
      } catch {
        /* keep the last known status */
      }
    }, 5000);
    return () => clearInterval(t);
  }, [run, runActive, loadDashboard]);

  const startRun = async () => {
    setError(null);
    try {
      const r = await postJson<{ run_id: string; as_of: string; parcels: string[] }>('runs', { parcel_ids: [parcelId] });
      setRun({ run_id: r.run_id, status: 'queued', as_of: r.as_of, parcels: r.parcels, message: 'Queued' });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not start monitoring');
    }
  };

  const state = dash?.state ?? null;
  const looks = useMemo(() => state?.looks ?? [], [state]);
  const frames = useMemo(() => dash?.frames ?? [], [dash]);
  const alerts = useMemo(() => dash?.alerts ?? [], [dash]);

  // One season axis for the timeline and both charts: stage spans from the images' stages,
  // sowing / canopy-start / harvest marks, and a date range covering all of them.
  const seasonEnd = state?.harvest_end ?? farm?.declared_harvest ?? null;
  // Stage bands: the crop's stage calendar from the backend; older backends fall back to image stages.
  const bands = useMemo(() => {
    const sched = dash?.stage_schedule;
    if (sched?.length) {
      return sched.filter((b) => b.stage !== 'pre-sowing')
        .map((b) => ({ start: b.start, end: b.end, label: b.stage.replace(/[_-]/g, ' ') }));
    }
    return stageBands(frames.filter((f) => f.product === 'ndvi').map((f) => ({ date: f.observed_on, stage: f.stage })), state?.as_of ?? null);
  }, [dash, frames, state]);
  const marks = useMemo<ChartMark[]>(() => {
    const out: ChartMark[] = [];
    if (farm?.declared_sowing) out.push({ x: farm.declared_sowing, label: 'Sown (declared)', color: '#13201B' });
    if (state?.sowing_model?.used && state.sowing_model.date) out.push({ x: state.sowing_model.date, label: 'Canopy start (satellite)', color: '#A3540C' });
    return out;
  }, [farm, state]);
  const xDomain = useMemo<[string, string] | undefined>(() => {
    const ds = frames.map((f) => f.observed_on).sort();
    const start = [ds[0], farm?.declared_sowing].filter(Boolean).sort()[0];
    const end = [ds[ds.length - 1], state?.as_of].filter(Boolean).sort().reverse()[0];
    return start && end ? [start, end] : undefined;
  }, [frames, farm, state]);

  if (loading || !user) {
    return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>;
  }

  const health = latestScored(looks);
  const villageOnly = (state?.pixel_class ?? farm?.pixel_class) === 'village_context';
  const observedDiffers = state?.crop_observed && farm?.declared_crop &&
    state.crop_observed.toLowerCase() !== farm.declared_crop.toLowerCase();

  return (
    <div className="flex min-w-0 flex-col">
      <header className="flex flex-col gap-3 border-b border-rule bg-card px-4 py-4 sm:px-8">
        <nav aria-label="Breadcrumb" className="text-[13px] text-ink-muted">
          <Link href="/farm-monitoring" className="hover:text-accent hover:underline">Farm portfolio</Link>
          <span aria-hidden="true"> / </span>
          <span className="text-ink-2">{farm?.external_ref || parcelId}</span>
        </nav>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2.5">
              {farm ? (
                <h1 className="font-display text-[26px] font-semibold tracking-tight text-ink">{farm.external_ref || parcelId}</h1>
              ) : <Skeleton className="h-8 w-56" />}
              {state?.stage && (
                <Pill tone="brand">{sentenceCase(state.stage)}{state.das != null ? ` · DAS ${state.das}` : ''}</Pill>
              )}
              {state && <HealthPill health={health?.class} villageContext={villageOnly} />}
              {farm && farm.status !== 'active' && <StatusBadge status={farm.status} />}
              {farm?.pixel_class && <Pill tone="neutral">{PIXEL_CLASS_LABELS[farm.pixel_class]}</Pill>}
            </div>
            {farm && (
              <p className="text-[14px] text-ink-2">
                {[
                  farm.declared_crop ? sentenceCase(farm.declared_crop) : null,
                  farm.declared_sowing ? `sown ${fmtDate(farm.declared_sowing)}` : null,
                  [farm.lgd?.village, farm.lgd?.taluka, farm.lgd?.district, farm.lgd?.state].filter(Boolean).join(', '),
                  farm.area_ha != null ? formatHa(farm.area_ha) : null,
                  state ? `updated ${fmtDate(state.as_of)}` : null,
                ].filter(Boolean).join(' · ')}
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <DownloadMenu parcelId={parcelId} frames={frames} product={product} date={date} />
            {farm?.status === 'active' && (
              <button type="button" onClick={() => void startRun()} disabled={runActive} className={BTN_PRIMARY}>
                {runActive ? 'Monitoring…' : state ? 'Update now' : 'Start monitoring'}
              </button>
            )}
          </div>
        </div>
      </header>

      <div className="flex flex-col gap-5 px-4 py-5 sm:px-8">
        {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}
        <RunBanner run={run} />
        {!dashLoading && !state && !runActive && (
          <p className="rounded-lg border border-rule bg-card px-4 py-3 text-sm text-ink-2">
            No monitoring results yet. Press <b>Start monitoring</b> to process the season from sowing to harvest.
          </p>
        )}
        {observedDiffers && (
          <p className="rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">
            The growth curve looks more like <b>{state!.crop_observed}</b> than {farm!.declared_crop}. Check the crop on the ground.
          </p>
        )}

        <div className="flex flex-wrap items-start gap-4">
          <div className="min-w-0 flex-[1.7_1_520px]">
            <FarmMapPanel farm={farm} frames={frames} legends={dash?.legends ?? {}} looks={looks} product={product}
                          onProduct={setProduct} date={date} onDate={setDate} loading={dashLoading}
                          bands={bands} marks={marks} seasonEnd={seasonEnd} />
          </div>
          <aside aria-label="Field brief" className="flex min-w-0 flex-[1_1_320px] flex-col gap-3">
            <StageCard dash={dash} loading={dashLoading} />
            <HealthCard dash={dash} loading={dashLoading} villageOnly={villageOnly} />
            <RiskCard dash={dash} loading={dashLoading} />
            <YieldCard dash={dash} loading={dashLoading} />
          </aside>
        </div>

        <div className="grid items-stretch gap-4 xl:grid-cols-2 xl:[&>*]:h-[560px]">
          <GrowthCard frames={frames} product={product} date={date} loading={dashLoading} bands={bands} marks={marks}
                      xDomain={xDomain} legends={dash?.legends ?? {}} />
          <ConditionPanel looks={looks} frames={frames} alerts={alerts} loading={dashLoading} selectedDate={date}
                          sowing={farm?.declared_sowing}
                          onPickDate={(d, p) => { setDate(d); if (p) setProduct(p); window.scrollTo({ top: 0, behavior: 'smooth' }); }} />
        </div>

        <WeatherPanel weather={dash?.weather ?? null} alerts={alerts} loading={dashLoading}
                      xDomain={xDomain} bands={bands} marks={marks} />
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ field brief */

function BriefCard({ label, note, children }: { label: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3 rounded-[14px] border border-rule bg-card px-[18px] py-4">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-[15px] font-semibold text-ink">{label}</h2>
        {note && <span className="text-[12px] text-ink-muted">{note}</span>}
      </div>
      {children}
    </section>
  );
}

function Figure({ value, label, tone }: { value: string; label: string; tone?: 'warn' | 'bad' | 'ok' }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <span className={`font-display tabular truncate text-[22px] font-semibold ${
        tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-warn' : tone === 'ok' ? 'text-ok' : 'text-ink'
      }`}>{value}</span>
      <span className="text-[14px] font-medium text-ink-2">{label}</span>
    </div>
  );
}

function StageCard({ dash, loading }: { dash: FarmDashboard | null; loading: boolean }) {
  const state = dash?.state;
  const farm = dash?.farm;
  const model = state?.sowing_model?.used ? state.sowing_model : null;
  if (loading) return <BriefCard label="Crop stage"><SkeletonBlock lines={4} /></BriefCard>;
  if (!state) return <BriefCard label="Crop stage"><p className="text-sm text-ink-2">Appears after the first monitoring run.</p></BriefCard>;

  const asOf = state.as_of;
  const start = model?.date ?? farm?.declared_sowing ?? null;
  const end = state.harvest_end ?? farm?.declared_harvest ?? null;
  const progress = start && end ? Math.max(0, Math.min(100, (daysBetween(start, asOf) / Math.max(1, daysBetween(start, end))) * 100)) : null;
  const toHarvest = state.harvest_start ? daysBetween(asOf, state.harvest_start) : null;
  const sowLabel = farm?.sowing_type ? SOWING_DATE_LABELS[farm.sowing_type] : 'Sowing';

  return (
    <BriefCard label="Crop stage" note="fitted to this field's canopy">
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <span className="font-display text-[26px] font-semibold text-ink">{sentenceCase(state.stage)}</span>
        {toHarvest != null && (
          <span className="text-[14px] text-ink-2">{toHarvest > 0 ? `${toHarvest} days to harvest window` : 'in the harvest window'}</span>
        )}
      </div>
      {progress != null && (
        <div className="h-2 rounded-full bg-rule-soft" role="progressbar" aria-label="Season progress"
             aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100}>
          <span className="block h-2 rounded-full bg-accent" style={{ width: `${progress}%` }} />
        </div>
      )}
      <dl className="flex flex-col gap-2.5 text-[14px]">
        <Line k={`${sowLabel}, declared`} v={fmtDate(farm?.declared_sowing, false)} />
        {model && (
          <Line k="Canopy start, satellite" v={<>{fmtDate(model.date, false)}
            {model.shift_days ? <span className="ml-1 text-accent-gold">{model.shift_days > 0 ? '+' : ''}{model.shift_days} d</span> : null}</>} />
        )}
        {model?.stretch != null && <Line k="Season length vs reference" v={`${model.stretch.toFixed(2)}×`} />}
        <Line k="Harvest window, forecast" v={state.harvest_start ? `${fmtDate(state.harvest_start, false)} – ${fmtDate(state.harvest_end, false)}` : 'not yet estimated'} />
        {farm?.declared_harvest && <Line k="Harvest, declared" v={fmtDate(farm.declared_harvest, false)} />}
      </dl>
      {state.picks && state.picks.length > 0 && (
        <div className="flex flex-col gap-1.5 border-t border-rule-soft pt-3">
          <span className="label-mono text-[10px]">Expected pickings</span>
          <div className="flex flex-wrap gap-1.5">
            {state.picks.map((p) => (
              <Pill key={p.pick} tone={p.status === 'done' ? 'ok' : p.status === 'due' ? 'warn' : 'neutral'}>
                #{p.pick} {fmtDate(p.expected, false)} · {p.status}
              </Pill>
            ))}
          </div>
          <span className="text-[12.5px] text-ink-muted">Expected dates from the crop calendar, not observed picks.</span>
        </div>
      )}
    </BriefCard>
  );
}

function Line({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-ink-2">{k}</dt>
      <dd className="tabular text-right font-semibold text-ink">{v}</dd>
    </div>
  );
}

function latestOf(frames: Frame[], product: string): Frame | undefined {
  return frames.filter((f) => f.product === product && f.stats?.mean != null)
    .sort((a, b) => (a.observed_on < b.observed_on ? -1 : 1)).pop();
}

function HealthCard({ dash, loading, villageOnly }: { dash: FarmDashboard | null; loading: boolean; villageOnly: boolean }) {
  const state = dash?.state;
  const looks = state?.looks ?? [];
  const frames = dash?.frames ?? [];
  if (loading) return <BriefCard label="Crop health"><SkeletonBlock lines={3} /></BriefCard>;
  if (!state) return null;

  const health = latestScored(looks);
  const scored = looks.filter((l) => l.class && SCORED.includes(l.class));
  const stressed = scored.filter((l) => l.class !== 'healthy');
  const ndvi = latestOf(frames, 'ndvi');
  const ndmi = latestOf(frames, 'ndmi');
  const ndreZ = [...looks].reverse().find((l) => l.z?.ndre != null && l.class !== 'establishing')?.z?.ndre;
  const nutrient = nutrientStatus(ndreZ);
  const village = dash?.village;
  const villageName = dash?.farm.lgd?.village;
  const others = Math.max(0, (village?.parcel_count ?? 1) - 1);
  // What the latest look was scored against (raster engine stress.Reference.source):
  // cohort / crop_village = other farms of this crop in the village; crop_curve* = the reference curve.
  const ref = health?.reference;

  return (
    <BriefCard label="Crop health" note={health ? fmtDate(health.date, false) : undefined}>
      <div className="grid grid-cols-3 gap-2.5">
        <Figure value={ndvi?.stats.mean != null ? ndvi.stats.mean.toFixed(2) : '—'} label="Vigour (NDVI)" />
        <Figure value={ndmi?.stats.mean != null ? ndmi.stats.mean.toFixed(2) : '—'} label="Moisture (NDMI)" />
        <Figure value={scored.length ? `${stressed.length}/${scored.length}` : '—'} label="Stressed passes"
                tone={stressed.length ? 'warn' : undefined} />
      </div>
      {nutrient && (
        <p className="flex items-center gap-2 text-[14px] text-ink-2">
          <span className="h-2 w-2 rounded-full" style={{ background: nutrient.color }} aria-hidden />
          Canopy nitrogen: <b className="font-medium text-ink">{nutrient.label}</b>
        </p>
      )}
      {villageOnly ? (
        <p className="rounded-[10px] bg-rule-soft px-3 py-2.5 text-[14px] leading-relaxed text-ink-2">
          <b className="text-ink">Village context only.</b> This plot is too small for its own health score; stage and
          risk windows come from the village.
        </p>
      ) : health && (ref === 'cohort' || ref === 'crop_village') && others > 0 ? (
        <div className="flex flex-col gap-1.5 rounded-[10px] bg-info-bg px-3 py-2.5">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[14px] font-semibold text-info">{LOOK_STYLE[health.class!]?.label ?? 'Compared'} against the village</span>
            <span className="text-[12.5px] text-info">{others} other farm{others === 1 ? '' : 's'}{villageName ? ` in ${villageName}` : ''}</span>
          </div>
          <span className="text-[13px] text-ink-2">Compared with the other monitored farms of the same crop in the village at the same crop age.</span>
        </div>
      ) : health ? (
        <p className="rounded-[10px] bg-rule-soft px-3 py-2.5 text-[14px] leading-relaxed text-ink-2">
          Compared with the crop&apos;s reference growth curve.
          {others === 0 ? ' A village comparison starts when another farm of this crop is monitored here.' : ''}
        </p>
      ) : (
        <p className="rounded-[10px] bg-rule-soft px-3 py-2.5 text-[14px] leading-relaxed text-ink-2">
          Not compared yet: no other monitored farm of this crop nearby and no reference curve for it.
        </p>
      )}
    </BriefCard>
  );
}

function RiskCard({ dash, loading }: { dash: FarmDashboard | null; loading: boolean }) {
  if (loading) return <BriefCard label="Risk windows"><SkeletonBlock lines={2} /></BriefCard>;
  if (!dash?.state) return null;
  const t = todayIso();
  const pests = (dash.alerts ?? []).filter((a) => PEST_TYPES.includes(a.type));
  const open = pests.filter((a) => a.starts <= t && a.expires >= t);
  const soon = pests.filter((a) => a.starts > t);
  const weatherFc = (dash.alerts ?? []).filter((a) => ['heavy_rain', 'heat', 'dry_spell'].includes(a.type) && a.evidence?.forecast);
  return (
    <BriefCard label="Risk windows" note="stage × weather">
      <div className="flex flex-wrap items-baseline gap-x-2.5">
        <span className={`font-display text-[22px] font-semibold ${open.length ? 'text-bad' : 'text-ok'}`}>
          {open.length ? `${open.length} open` : 'None open'}
        </span>
        <span className="text-[14px] text-ink-2">{soon.length} coming up · {pests.length} this season</span>
      </div>
      {open.slice(0, 3).map((a) => (
        <p key={a.alert_id} className="text-[14px] text-ink-2">
          <b className="font-medium text-ink">{a.agent || sentenceCase(a.type)}</b> until {fmtDate(a.expires, false)}
        </p>
      ))}
      <span className="text-[14px] text-ink-2">
        {weatherFc.length ? `${weatherFc.length} weather alert${weatherFc.length === 1 ? '' : 's'} in the 16-day forecast.` : 'No heavy rain, heat or dry spell in the forecast.'}
      </span>
      <span className="text-[12.5px] text-ink-muted">Conditions that favour a pest or disease, not detections.</span>
    </BriefCard>
  );
}

function YieldCard({ dash, loading }: { dash: FarmDashboard | null; loading: boolean }) {
  const y = dash?.state?.yield_estimate;
  if (loading || !y || (y.yield_index == null && y.yield_t_ha == null)) return null;
  const calibrated = y.yield_t_ha != null;
  return (
    <section className="flex flex-col gap-1.5 rounded-[14px] border border-dashed border-rule-strong bg-paper-raised px-[18px] py-3.5">
      <span className="label-mono">{calibrated ? 'Yield estimate' : 'Yield index · not calibrated'}</span>
      <span className="text-[14px] leading-relaxed text-ink-2">
        {calibrated
          ? `${y.yield_t_ha} t/ha${y.yield_p10 != null ? ` (${y.yield_p10}–${y.yield_p90})` : ''}. ${y.label ?? ''}`
          : `${Math.round(y.yield_index! * 100)}% of the crop's expected curve at this field's own timing. Relative only; it becomes a peer index once more same-crop farms are monitored.`}
      </span>
    </section>
  );
}

/* ------------------------------------------------------------------ lower sections */

/** Value range per layer, so the curve keeps one honest scale from date to date. */
const CURVE_DOMAIN: Record<string, [number, number]> = {
  ndvi: [-0.1, 1], ndre: [-0.1, 0.7], ndmi: [-0.4, 0.6], ndwi: [-0.6, 0.4],
  anomaly: [-3.5, 2], vh: [-30, -8], vv: [-22, -2], stress_class: [0, 100],
};

/** The map layer through the season: farm average, the field's spread (p10–p90), and the chosen date. */
function GrowthCard({ frames, product, date, loading, bands, marks, xDomain, legends }: {
  frames: Frame[]; product: string; date: string | null; loading: boolean; bands: ReturnType<typeof stageBands>;
  marks: ChartMark[]; xDomain?: [string, string]; legends: Record<string, RasterLegend>;
}) {
  const opt = INDEX_OPTIONS.find((o) => o.key === product);
  const isClass = legends[product]?.kind === 'classes';
  const list = frames.filter((f) => f.product === product).sort((a, b) => (a.observed_on < b.observed_on ? -1 : 1));
  // A class layer (stress map) has no mean: plot the share of the field under stress instead.
  const stressShare = (f: Frame) => {
    const share = f.stats?.class_share;
    if (!share) return null;
    const bad = ['2', '3', '4'].reduce((s, k) => s + (share[k] ?? 0), 0);
    return Math.round(bad * 100);
  };
  const series = isClass
    ? [{ key: product, label: 'Field under stress (%)', color: SERIES[0], points: list.map((f) => ({ x: f.observed_on, y: stressShare(f) })) }]
    : [
      { key: product, label: `${opt?.short ?? product} · farm average`, color: SERIES[0], points: list.map((f) => ({ x: f.observed_on, y: f.stats?.mean ?? null })) },
      { key: `${product}-p90`, label: 'Best 10% of the field', color: '#7FA6E8', dashed: true, points: list.map((f) => ({ x: f.observed_on, y: f.stats?.p90 ?? null })) },
      { key: `${product}-p10`, label: 'Weakest 10% of the field', color: '#D9761E', dashed: true, points: list.map((f) => ({ x: f.observed_on, y: f.stats?.p10 ?? null })) },
    ];
  const at = date ? list.reduce<Frame | null>((best, f) =>
    !best || Math.abs(Date.parse(f.observed_on) - Date.parse(date)) < Math.abs(Date.parse(best.observed_on) - Date.parse(date)) ? f : best, null) : null;
  const allMarks = at ? [...marks, { x: at.observed_on, label: 'Map date', color: '#13201B' }] : marks;
  const yFmt = (v: number) => (isClass ? `${Math.round(v)}%` : fmtValue(product, v, legends[product]).replace(/^z /, ''));
  return (
    <Card title={`${opt?.label ?? product} through the season`}
          subtitle={`Follows the map layer. ${isClass ? 'Share of the field in a stress class at each pass.' : 'Farm average at each clear pass, with the weakest and best 10% of the field.'}`}
          className="flex h-full flex-col">
      {loading ? <Skeleton className="h-52 w-full" /> : !list.length ? (
        <p className="text-xs text-ink-muted">No {opt?.short?.toLowerCase() ?? product} images yet.</p>
      ) : (
        <LineChart series={series} yDomain={CURVE_DOMAIN[product]} bands={bands} marks={allMarks} xDomain={xDomain}
                   height={440} format={yFmt} />
      )}
    </Card>
  );
}

/** Header button: download the GeoTIFF on the map (this layer, this date), or another layer of that date. */
function DownloadMenu({ parcelId, frames, product, date }: {
  parcelId: string; frames: Frame[]; product: string; date: string | null;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);
  if (!frames.length) return null;
  const href = (f: Frame) => `/api/farm-monitoring/parcels/${parcelId}/rasters/${f.raster_id}/file`;
  const layer = frames.filter((f) => f.product === product);
  const current = date && layer.length
    ? layer.reduce((best, f) => (Math.abs(Date.parse(f.observed_on) - Date.parse(date)) < Math.abs(Date.parse(best.observed_on) - Date.parse(date)) ? f : best))
    : layer[layer.length - 1];
  const sameDay = current ? frames.filter((f) => f.observed_on === current.observed_on && f !== current) : [];
  const name = (k: string) => INDEX_OPTIONS.find((o) => o.key === k)?.short ?? sentenceCase(k);
  return (
    <div ref={boxRef} className="relative">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-haspopup="menu" aria-expanded={open} className={BTN_SECONDARY}>
        Download imagery ▾
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-[1300] mt-2 w-[300px] rounded-[14px] border border-rule bg-card p-2 shadow-overlay">
          {current && (
            <a role="menuitem" href={href(current)} target="_blank" rel="noreferrer"
               className="flex flex-col rounded-lg bg-ok-bg px-3 py-2.5 hover:brightness-95">
              <span className="text-[14px] font-semibold text-ink">On the map now</span>
              <span className="text-[13px] text-ink-2">{name(current.product)} · {fmtDate(current.observed_on)} · GeoTIFF</span>
            </a>
          )}
          {sameDay.length > 0 && (
            <>
              <p className="label-mono px-3 pb-1 pt-3 text-[10px]">Other layers, same date</p>
              {sameDay.map((f) => (
                <a key={f.raster_id} role="menuitem" href={href(f)} target="_blank" rel="noreferrer"
                   className="flex justify-between rounded-lg px-3 py-1.5 text-[13px] text-ink hover:bg-paper-raised">
                  {name(f.product)}<span className="text-ink-muted">GeoTIFF</span>
                </a>
              ))}
            </>
          )}
          <p className="mt-1 border-t border-rule-soft px-3 pt-2 text-[12px] text-ink-muted">
            {frames.length} images this season. Pick another date on the map to download it.
          </p>
        </div>
      )}
    </div>
  );
}

function RunBanner({ run }: { run: RunStatus | null }) {
  if (!run) return null;
  if (run.status === 'queued' || run.status === 'running') {
    return (
      <div className="flex items-center gap-2.5 rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">
        <span className="inline-block h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-warn border-t-transparent" />
        <span>
          <b>Monitoring in progress.</b> Processing satellite imagery from sowing to {fmtDate(run.as_of)}; this takes a few
          minutes. The page updates by itself.{run.message ? ` ${run.message}` : ''}
        </span>
      </div>
    );
  }
  if (run.status === 'failed') {
    return <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad"><b>Monitoring did not finish.</b> {run.message}</p>;
  }
  return null;
}
