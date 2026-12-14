'use client';

/**
 * Farm detail: one farm's season.
 *
 * Layout: a compact header (farm code and status chips); section 1, the farm and
 * farmer with the season at a glance (stage, harvest, health, risk, yield); section 2,
 * the satellite map beside the crop health status (chart + table per tab) at the same
 * height, the map's date driving both; then weather on the same season axis.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useAuth } from '../../../components/providers/AuthProvider';
import { KnowledgeBadge } from '../../../components/knowledge/KnowledgeBadge';
import { VillageConditionChip } from '../../../components/village/VillageNormalChart';
import { DroughtSummary } from '../../../components/village/DroughtPanel';
import { formatHa } from '../../../(classification-monitoring)/classification/types';
import { stageBands, type ChartMark } from '../../_components/charts';
import { ConditionPanel } from '../../_components/ConditionPanel';
import { FarmMapPanel, INDEX_OPTIONS } from '../../_components/FarmMapPanel';
import {
  BTN_PRIMARY, BTN_SECONDARY, HealthPill, LOOK_STYLE, Pill, SCORED, Skeleton, SkeletonBlock, StatusBadge, daysBetween,
  farmName, fmtDate, latestScored, nutrientStatus, sentenceCase, todayIso,
} from '../../_components/ui';
import { WeatherPanel } from '../../_components/WeatherPanel';
import { AlertLog } from '../../_components/AlertLog';
import { SignalsTable } from '../../_components/SignalsTable';
import { BoundaryCard } from '../../_components/BoundaryCard';
import { BoundaryStatusChip } from '../../../components/boundary/BoundaryReview';
import { SowingEvidence } from '../../../components/sowing/SowingEvidence';
import { radiationUseLine, yieldTitle } from '../../../components/yield/YieldEstimators';
import { fmApi, patchJson, postJson } from '../../_lib/api';
import { villageHref } from '../../_lib/village';
import {
  PIXEL_CLASS_LABELS,
  SOWING_DATE_LABELS,
  type FarmDashboard,
  type Frame,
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
  // The page loads in three parts side by side; each panel shows as soon as its part arrives.
  const [dashLoading, setDashLoading] = useState(true);        // summary: farm, state, alerts, stages
  const [framesLoading, setFramesLoading] = useState(true);    // image index: map, date strip, index charts
  const [weatherLoading, setWeatherLoading] = useState(true);
  const [run, setRun] = useState<RunStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [product, setProduct] = useState('ndvi');
  const [date, setDate] = useState<string | null>(null);

  useEffect(() => {
    if (!loading && !user) router.replace(`/login?callbackUrl=/farm-monitoring/${parcelId}`);
  }, [loading, user, router, parcelId]);

  const loadDashboard = useCallback(async () => {
    const empty: FarmDashboard = { farm: null as unknown as FarmDashboard['farm'], state: null, history: [], alerts: [],
      weather: {} as FarmDashboard['weather'], frames: [], legends: {}, stage_schedule: null, village: null };
    const merge = (part: Partial<FarmDashboard>) => setDash((d) => ({ ...(d ?? empty), ...part }));
    const fail = (e: unknown, what: string) => setError(e instanceof Error ? e.message : `Could not load the ${what}`);
    await Promise.all([
      fmApi<Pick<FarmDashboard, 'farm' | 'state' | 'alerts' | 'village' | 'stage_schedule'>>(`parcels/${parcelId}/summary`)
        .then((d) => { merge(d); setFarm(d.farm); setError(null); })
        .catch((e) => fail(e, 'monitoring results'))
        .finally(() => setDashLoading(false)),
      fmApi<Pick<FarmDashboard, 'frames' | 'legends'>>(`parcels/${parcelId}/frames`)
        .then(merge)
        .catch((e) => fail(e, 'satellite images'))
        .finally(() => setFramesLoading(false)),
      fmApi<Pick<FarmDashboard, 'weather'>>(`parcels/${parcelId}/weather`)
        .then(merge)
        .catch((e) => fail(e, 'weather'))
        .finally(() => setWeatherLoading(false)),
    ]);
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
  const name = farm ? farmName(farm) : parcelId;

  return (
    <div className="flex min-w-0 flex-col">
      <header className="flex flex-col gap-2 border-b border-rule bg-card px-4 py-4 sm:px-8">
        <nav aria-label="Breadcrumb" className="text-[13px] text-ink-muted">
          <Link href="/farm-monitoring" className="hover:text-accent hover:underline">Farm portfolio</Link>
          <span aria-hidden="true"> / </span>
          <span className="text-ink-2">{name}</span>
        </nav>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            {farm ? (
              <h1 className="font-display text-[26px] font-semibold tracking-tight text-ink">{name}</h1>
            ) : <Skeleton className="h-8 w-56" />}
            {state?.stage && (
              <Pill tone="brand">{sentenceCase(state.stage)}{state.das != null ? ` · DAS ${state.das}` : ''}</Pill>
            )}
            {state && <HealthPill health={health?.class} villageContext={villageOnly} />}
            {farm && farm.status !== 'active' && <StatusBadge status={farm.status} />}
            {farm?.pixel_class && <Pill tone="neutral">{PIXEL_CLASS_LABELS[farm.pixel_class]}</Pill>}
            {state?.knowledge && <KnowledgeBadge knowledge={state.knowledge} crop={farm?.declared_crop ?? state.crop_declared} />}
            {state?.boundary?.status && state.boundary.status !== 'consistent' && (
              <BoundaryStatusChip status={state.boundary.status} stage={state.boundary.review_stage} />
            )}
            {state && <span className="text-[13px] text-ink-muted">Updated {fmtDate(state.as_of)}</span>}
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

      <div className="flex flex-col gap-4 px-4 py-5 sm:px-8">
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

        {/* 1 · Farm and farmer, and the season at a glance */}
        <FarmSummary farm={farm} dash={dash} loading={dashLoading} villageOnly={villageOnly}
                     onFarmer={(f) => { setFarm(f); setDash((d) => (d ? { ...d, farm: f } : d)); }} />

        {/* 2 · Map and crop health status, side by side at the same height */}
        <div className="grid gap-4 xl:grid-cols-2">
          <div className="min-w-0">
            <FarmMapPanel farm={farm} frames={frames} legends={dash?.legends ?? {}} looks={looks} product={product}
                          onProduct={setProduct} date={date} onDate={setDate} loading={framesLoading}
                          bands={bands} marks={marks} seasonEnd={seasonEnd} />
          </div>
          <div className="relative min-w-0">
            <div className="h-[720px] xl:absolute xl:inset-0 xl:h-auto">
              <ConditionPanel looks={looks} frames={frames} alerts={alerts} loading={dashLoading || framesLoading} selectedDate={date}
                              sowing={farm?.declared_sowing} legends={dash?.legends ?? {}} bands={bands} marks={marks}
                              xDomain={xDomain} product={product}
                              onPickDate={(d, p) => { setDate(d); if (p) setProduct(p); }} />
            </div>
          </div>
        </div>

        <WeatherPanel weather={dash?.weather ?? null} alerts={alerts} loading={weatherLoading}
                      xDomain={xDomain} bands={bands} marks={marks} bucket={state?.knowledge?.water_balance ?? null}
                      water={state?.water ?? null} />

        {/* Boundary check and alert log side by side on wide screens; stacked below xl. */}
        <div className={`grid gap-4 ${farm && state ? 'xl:grid-cols-2' : ''}`}>
          {farm && <div className="min-w-0 [&>*]:h-full"><BoundaryCard parcelId={parcelId} drawn={farm.geometry}
                               onChanged={() => { void fmApi<ParcelView>(`parcels/${parcelId}`).then(setFarm); }} /></div>}
          {state && <div className="min-w-0 [&>*]:h-full"><AlertLog alerts={alerts} /></div>}
        </div>
        {state && <SignalsTable parcelId={parcelId} />}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ section 1: farm summary */

/** A compact season tile: small label, one big value, at most a few short lines. */
function Tile({ label, value, tone, lines, children, title }: {
  label: string; value: React.ReactNode; tone?: 'ok' | 'warn' | 'bad';
  lines?: Array<React.ReactNode | null | false | undefined>; children?: React.ReactNode; title?: string;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1 rounded-[12px] border border-rule bg-paper-raised px-3.5 py-3" title={title}>
      <span className="label-mono text-[10px]">{label}</span>
      <span className={`font-display truncate text-[20px] font-semibold leading-tight ${
        tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-warn' : tone === 'ok' ? 'text-ok' : 'text-ink'
      }`}>{value}</span>
      {children}
      {(lines ?? []).filter(Boolean).map((l, i) => (
        <span key={i} className="truncate text-[12.5px] text-ink-2">{l}</span>
      ))}
    </div>
  );
}

function FarmSummary({ farm, dash, loading, villageOnly, onFarmer }: {
  farm: ParcelView | null; dash: FarmDashboard | null; loading: boolean; villageOnly: boolean;
  onFarmer: (f: ParcelView) => void;
}) {
  const state = dash?.state ?? null;
  const looks = state?.looks ?? [];
  const frames = dash?.frames ?? [];
  const place = [farm?.lgd?.village, farm?.lgd?.taluka, farm?.lgd?.district, farm?.lgd?.state].filter(Boolean).join(', ');

  // Stage
  const model = state?.sowing_model?.used ? state.sowing_model : null;
  // The farmer's date checked against the canopy (backend state_updater.declared_sowing_check).
  const check = state?.sowing_model?.declared_check ?? null;
  const start = model?.date ?? farm?.declared_sowing ?? null;
  const end = state?.harvest_end ?? farm?.declared_harvest ?? null;
  const progress = state && start && end
    ? Math.max(0, Math.min(100, (daysBetween(start, state.as_of) / Math.max(1, daysBetween(start, end))) * 100)) : null;
  const toHarvest = state?.harvest_start ? daysBetween(state.as_of, state.harvest_start) : null;
  const nextPick = state?.picks?.find((p) => p.status === 'due' || p.status === 'upcoming');

  // Health
  const health = latestScored(looks);
  const scored = looks.filter((l) => l.class && SCORED.includes(l.class));
  const stressed = scored.filter((l) => l.class !== 'healthy');
  const ndvi = latestOf(frames, 'ndvi');
  const ndmi = latestOf(frames, 'ndmi');
  const ref = health?.reference;
  const others = Math.max(0, (dash?.village?.parcel_count ?? 1) - 1);
  const against = (ref === 'cohort' || ref === 'crop_village') && others > 0
    ? `vs ${others} farm${others === 1 ? '' : 's'} nearby` : 'vs crop reference';
  const ndreZ = [...looks].reverse().find((l) => l.z?.ndre != null && l.class !== 'establishing')?.z?.ndre;
  const nutrient = nutrientStatus(ndreZ);

  // Risk windows
  const t = todayIso();
  const pests = (dash?.alerts ?? []).filter((a) => PEST_TYPES.includes(a.type));
  const open = pests.filter((a) => a.starts <= t && a.expires >= t);
  const soon = pests.filter((a) => a.starts > t);
  const weatherFc = (dash?.alerts ?? []).filter((a) => ['heavy_rain', 'heat', 'dry_spell'].includes(a.type) && a.evidence?.forecast);
  // Heat / cold at a sensitive stage (S5): weather risk windows from the crop's rules.
  const stressWins = (dash?.alerts ?? []).filter((a) => a.type === 'heat_stress_window' || a.type === 'cold_stress_window');
  const stressOpen = stressWins.filter((a) => a.starts <= t && a.expires >= t);
  const clock = state?.phenology_clock;

  const y = state?.yield_estimate;
  const calibrated = y?.yield_t_ha != null;
  const ru = y?.radiation_use?.basis === 'radiation_use' && y.radiation_use.yield_t_ha != null ? y.radiation_use : null;
  const hasYield = !!y && (y.yield_index != null || calibrated);
  // S7: the published value is the median of both lines when both are calibrated (combined);
  // otherwise the anchored value or index. The attainable (radiation-use) line is shown beside it.
  const yieldValue = !hasYield ? '—'
    : y!.combined ? `${y!.combined.yield_t_ha} t/ha`
      : calibrated ? `${y!.yield_t_ha} t/ha` : `${Math.round(y!.yield_index! * 100)}%`;

  return (
    <section aria-label="Farm summary"
             className="grid gap-4 rounded-[14px] border border-rule-strong bg-card p-4 shadow-raised lg:grid-cols-[minmax(240px,300px)_1fr]">
      <div className="flex min-w-0 flex-col gap-2.5 lg:border-r lg:border-rule lg:pr-4">
        <span className="label-mono text-[10px]">Farm &amp; farmer</span>
        {farm ? <FarmerName key={farm.parcel_id} farm={farm} onSaved={onFarmer} /> : <Skeleton className="h-6 w-40" />}
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[13px]">
          <dt className="text-ink-muted">Crop</dt>
          <dd className="truncate font-medium text-ink">{farm?.declared_crop ? sentenceCase(farm.declared_crop) : '—'}</dd>
          <dt className="text-ink-muted">Area</dt>
          <dd className="font-medium text-ink">{farm?.area_ha != null ? formatHa(farm.area_ha) : '—'}</dd>
          <dt className="text-ink-muted">Place</dt>
          <dd className="truncate font-medium text-ink" title={place}>{place || '—'}</dd>
          <dt className="text-ink-muted">{farm?.sowing_type ? SOWING_DATE_LABELS[farm.sowing_type] : 'Sown'}</dt>
          <dd className="font-medium text-ink">
            {fmtDate(farm?.declared_sowing)}
            {check && <span className="ml-1 font-normal text-ink-muted">(declared)</span>}
          </dd>
          {check && (
            <>
              <dt className="text-ink-muted">Canopy says</dt>
              <dd className={`font-medium ${check.status === 'corrected' ? 'text-warn' : 'text-ok'}`}
                  title={check.note ?? undefined}>
                {fmtDate(check.observed)}
                {' · '}
                {check.status === 'corrected'
                  ? `${(check.days ?? 0) > 0 ? '+' : ''}${check.days ?? daysBetween(check.declared, check.observed)} d, date corrected`
                  : 'matches the declared date'}
              </dd>
            </>
          )}
          {state?.sowing_model?.evidence && (
            <>
              <dt className="text-ink-muted">Satellite</dt>
              <dd><SowingEvidence evidence={state.sowing_model.evidence} label="Sowing cues" /></dd>
            </>
          )}
          {farm?.lgd?.village && (
            <>
              <dt className="text-ink-muted">Village season</dt>
              <dd className="flex min-w-0 flex-wrap items-center gap-1.5">
                {dash?.village ? <VillageConditionChip status={dash.village.village_condition?.status} />
                  : <span className="text-ink-muted">{loading ? '…' : 'Not built yet'}</span>}
                <Link href={villageHref(farm.lgd)} className="text-[12.5px] font-medium text-accent hover:underline">Village view →</Link>
              </dd>
              {dash?.village?.drought && (
                <>
                  <dt className="text-ink-muted">Village drought</dt>
                  <dd><DroughtSummary drought={dash.village.drought} /></dd>
                </>
              )}
            </>
          )}
        </dl>
        {check?.status === 'corrected' && check.note && (
          <p className="rounded-md bg-warn-bg px-2.5 py-1.5 text-[12px] text-warn">{check.note} Stage and harvest use the canopy date.</p>
        )}
      </div>

      {loading ? <SkeletonBlock lines={3} /> : !state ? (
        <p className="self-center text-sm text-ink-2">Stage, health and risk appear after the first monitoring run.</p>
      ) : (
        <div className="grid min-w-0 gap-2.5 sm:grid-cols-2 xl:grid-cols-5">
          <Tile label="Crop stage" value={sentenceCase(state.stage)} title="Fitted to this field's own canopy curve"
                lines={[
                  [state.das != null ? `Day ${state.das}` : null,
                    toHarvest != null ? (toHarvest > 0 ? `${toHarvest} d to harvest` : 'in harvest window') : null]
                    .filter(Boolean).join(' · ') || null,
                  model ? (
                    <>Canopy start {fmtDate(model.date, false)}
                      {model.shift_days ? <span className="text-accent-gold"> {model.shift_days > 0 ? '+' : ''}{model.shift_days} d</span> : null}</>
                  ) : null,
                  clock?.gdd_since_sowing != null
                    ? `${clock.gdd_since_sowing.toLocaleString('en-IN')} °C·d since sowing (base ${clock.base_temp_c} °C)${clock.clock === 'gdd' ? ' · stage clock' : ''}`
                    : null,
                ]}>
            {progress != null && (
              <div className="my-0.5 h-1.5 rounded-full bg-rule-soft" role="progressbar" aria-label="Season progress"
                   aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100}>
                <span className="block h-1.5 rounded-full bg-accent" style={{ width: `${progress}%` }} />
              </div>
            )}
          </Tile>
          <Tile label="Harvest window"
                value={state.harvest_start ? `${fmtDate(state.harvest_start, false)} – ${fmtDate(state.harvest_end, false)}` : 'Not yet'}
                title="Forecast from this field's fitted season"
                lines={[
                  nextPick ? `Pick ${nextPick.pick} expected ${fmtDate(nextPick.expected, false)}` : null,
                  farm?.declared_harvest ? `Declared ${fmtDate(farm.declared_harvest, false)}` : null,
                ]} />
          <Tile label="Crop health"
                value={villageOnly ? 'Village only' : health ? (LOOK_STYLE[health.class!]?.label ?? '—') : 'Not compared'}
                tone={villageOnly || !health ? undefined : health.class === 'healthy' ? 'ok' : health.class === 'severe' ? 'bad' : 'warn'}
                title={villageOnly ? 'Plot too small for its own health score; stage and risk come from the village' : undefined}
                lines={[
                  [ndvi?.stats.mean != null ? `NDVI ${ndvi.stats.mean.toFixed(2)}` : null,
                    ndmi?.stats.mean != null ? `NDMI ${ndmi.stats.mean.toFixed(2)}` : null].filter(Boolean).join(' · ') || null,
                  villageOnly ? 'Too small for a field score'
                    : scored.length ? `${stressed.length}/${scored.length} passes stressed · ${against}` : null,
                  nutrient ? `Chlorophyll: ${nutrient.label.toLowerCase()}` : null,
                ]} />
          <Tile label="Risk windows" value={open.length ? `${open.length} open` : 'None open'} tone={open.length ? 'bad' : 'ok'}
                title="Weather and crop stage that favour a pest or disease; not detections"
                lines={[
                  `${soon.length} coming up · ${pests.length} this season`,
                  stressWins.length
                    ? `${stressOpen.length ? `${stressOpen.length} heat/cold open · ` : ''}${stressWins.length} heat/cold window${stressWins.length === 1 ? '' : 's'}`
                    : null,
                  weatherFc.length
                    ? `${weatherFc.length} weather alert${weatherFc.length === 1 ? '' : 's'} in forecast`
                    : 'No weather alert in forecast',
                ]} />
          <Tile label={y?.combined || calibrated ? 'Yield estimate' : 'Yield index'}
                value={yieldValue}
                title={hasYield || ru ? yieldTitle(y) : undefined}
                lines={[
                  !hasYield ? (ru ? 'No index yet' : 'Not available yet')
                    : y!.combined ? `Range ${y!.combined.yield_p10}–${y!.combined.yield_p90} t/ha · 2 estimators`
                      : calibrated ? (y!.yield_p10 != null ? `Range ${y!.yield_p10}–${y!.yield_p90} t/ha` : null)
                        : 'of expected curve · not calibrated',
                  !y?.combined ? radiationUseLine(y) : null,
                ]} />
        </div>
      )}
    </section>
  );
}

/** The farmer's name with an inline editor (PATCH /v1/parcels/{id}). */
function FarmerName({ farm, onSaved }: { farm: ParcelView; onSaved: (f: ParcelView) => void }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(farm.farmer_name ?? '');
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      const f = await patchJson<ParcelView>(`parcels/${farm.parcel_id}`, { farmer_name: value.trim() || null });
      onSaved({ ...farm, ...f });
      setEditing(false);
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not save');
    } finally {
      setSaving(false);
    }
  };

  if (editing) {
    return (
      <form className="flex flex-col gap-1.5" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="flex gap-1.5">
          <input autoFocus value={value} onChange={(e) => setValue(e.target.value)} maxLength={200}
                 placeholder="Farmer name" aria-label="Farmer name"
                 className="h-9 min-w-0 flex-1 rounded-lg border border-rule-strong bg-card px-2.5 text-sm text-ink outline-none focus:border-ink-muted" />
          <button type="submit" disabled={saving} className={`${BTN_PRIMARY} !h-9 !px-3`}>{saving ? 'Saving…' : 'Save'}</button>
          <button type="button" onClick={() => { setEditing(false); setValue(farm.farmer_name ?? ''); setErr(null); }}
                  className={`${BTN_SECONDARY} !h-9 !px-2.5`}>Cancel</button>
        </div>
        {err && <span className="text-[12px] text-bad">{err}</span>}
      </form>
    );
  }
  return (
    <div className="flex min-w-0 items-baseline gap-2">
      {farm.farmer_name
        ? <span className="truncate text-[17px] font-semibold text-ink">{farm.farmer_name}</span>
        : <span className="text-[14px] text-ink-muted">Farmer not added</span>}
      <button type="button" onClick={() => setEditing(true)} className="shrink-0 text-[12.5px] font-medium text-accent hover:underline">
        {farm.farmer_name ? 'Edit' : 'Add name'}
      </button>
    </div>
  );
}

function latestOf(frames: Frame[], product: string): Frame | undefined {
  return frames.filter((f) => f.product === product && f.stats?.mean != null)
    .sort((a, b) => (a.observed_on < b.observed_on ? -1 : 1)).pop();
}

/* ------------------------------------------------------------------ header actions */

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
