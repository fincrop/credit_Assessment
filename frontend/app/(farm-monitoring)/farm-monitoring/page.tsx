'use client';

/**
 * Farm Monitoring › Farm portfolio.
 *
 * Every farm of this client in the top-bar location scope: a summary strip,
 * a map coloured by crop health, and a farm table (stage, health, risk
 * windows, last clear pass) with quick filters. "Register farms" switches the
 * map to drawing and the side panel to the registration form.
 */

import { Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import { countBySeason, seasonIdOf } from '../../lib/season';
import Link from 'next/link';
import { AgriStackImportBar, type AgriStackFarmer, type AgriStackPlot } from '../../components/agristack/AgriStackImportBar';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '../../components/providers/AuthProvider';
import { useScope } from '../../components/shell/ScopeProvider';
import { normalizeRole } from '../../lib/access';
import { AoiMap } from '../../(classification-monitoring)/classification/components/AoiMap';
import { AoiUpload } from '../../(classification-monitoring)/classification/components/AoiUpload';
import { formatHa, geometryAreaHa, geometryCentroid, type AreaOfInterest } from '../../(classification-monitoring)/classification/types';
import { fillLocationFromCoords } from '../../(credit-assessment)/farmer/lib/fillLocationFromCoords';
import { CropSelect } from '../_components/CropSelect';
import {
  BTN_PRIMARY, BTN_SECONDARY, HealthPill, LOOK_STYLE, StatusBadge, daysBetween, farmName, fmtDate, sentenceCase, todayIso,
} from '../_components/ui';
import { BoundaryStatusChip } from '../../components/boundary/BoundaryReview';
import { BoundaryReviewsBanner } from '../_components/BoundaryReviewsBanner';

/** Boundary findings worth a chip in the list (S18); gates such as too_early are not. */
const BOUNDARY_FINDINGS = new Set(['mixed_sowing', 'foreign_area', 'extends_beyond', 'displaced', 'mismatch']);
import { fmApi, postJson } from '../_lib/api';
import {
  SOWING_DATE_LABELS,
  SOWING_TYPE_LABELS,
  verdictLine,
  type CropOption,
  type ParcelView,
  type SowingType,
  type StorageStatus,
} from '../_lib/types';

type Mode = 'list' | 'register';
type Filter = 'all' | 'attention' | 'boundary' | 'harvest' | 'unmonitored';

interface DetectedPlace {
  state: string;
  district: string;
  taluka: string;
  village: string;
}

const EMPTY_PLACE: DetectedPlace = { state: '', district: '', taluka: '', village: '' };

const EMPTY_FORM = {
  /** The farmer's name (optional). The farm itself gets a code such as TG_Farm_001 on registration. */
  name: '',
  /** The source record's key (AgriStack plot), so registering the same plot twice returns one farm. */
  ref: '',
  crop: '',
  sowing_type: 'direct_sowing' as SowingType,
  sowing: '',
  harvest: '',
};

const NO_SCORE_COLOR = '#A9B5AF';
const PENDING_COLOR = '#7FA6E8';

type Bounds = [[number, number], [number, number]];

/** [[south, west], [north, east]] of a GeoJSON geometry. */
function geomBounds(g: GeoJSON.Geometry | null | undefined): Bounds | null {
  if (!g) return null;
  let s = 90, w = 180, n = -90, e = -180;
  const walk = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === 'number') {
      const [x, y] = c as number[];
      s = Math.min(s, y); n = Math.max(n, y); w = Math.min(w, x); e = Math.max(e, x);
    } else if (Array.isArray(c)) c.forEach(walk);
  };
  walk((g as { coordinates?: unknown }).coordinates);
  return s <= n ? [[s, w], [n, e]] : null;
}

function mergeBounds(list: Bounds[]): Bounds | null {
  if (!list.length) return null;
  return [
    [Math.min(...list.map((b) => b[0][0])), Math.min(...list.map((b) => b[0][1]))],
    [Math.max(...list.map((b) => b[1][0])), Math.max(...list.map((b) => b[1][1]))],
  ];
}

/**
 * Where most farms are: farms grouped on a ~25 km grid, the busiest cell and
 * its neighbours win (ties go to the larger total area). Farms spread over
 * two states would otherwise fit the map to the empty land between them.
 */
function mainArea(parcels: ParcelView[]): { bounds: Bounds | null; count: number } {
  const items = parcels
    .map((p) => ({ p, b: geomBounds(p.geometry as GeoJSON.Geometry | undefined) }))
    .filter((x): x is { p: ParcelView; b: Bounds } => x.b != null);
  if (!items.length) return { bounds: null, count: 0 };
  const CELL = 0.25;
  const cellOf = (b: Bounds) => [Math.floor((b[0][0] + b[1][0]) / 2 / CELL), Math.floor((b[0][1] + b[1][1]) / 2 / CELL)];
  const cells = new Map<string, { n: number; area: number }>();
  for (const { p, b } of items) {
    const [i, j] = cellOf(b);
    const k = `${i}:${j}`;
    const c = cells.get(k) ?? { n: 0, area: 0 };
    c.n += 1;
    c.area += typeof p.area_ha === 'number' ? p.area_ha : 0;
    cells.set(k, c);
  }
  let best: [number, number] = [0, 0];
  let bestScore = -1;
  for (const k of cells.keys()) {
    const [i, j] = k.split(':').map(Number);
    let n = 0, area = 0;
    for (let di = -1; di <= 1; di++) for (let dj = -1; dj <= 1; dj++) {
      const c = cells.get(`${i + di}:${j + dj}`);
      if (c) { n += c.n; area += c.area; }
    }
    const score = n * 1e6 + area;
    if (score > bestScore) { bestScore = score; best = [i, j]; }
  }
  const inMain = items.filter(({ b }) => {
    const [i, j] = cellOf(b);
    return Math.abs(i - best[0]) <= 1 && Math.abs(j - best[1]) <= 1;
  });
  return { bounds: mergeBounds(inMain.map((x) => x.b)), count: inMain.length };
}

function needsLook(p: ParcelView): boolean {
  const s = p.summary;
  return !!s && (s.risk_windows_open > 0 || s.health === 'moderate' || s.health === 'severe' || s.health === 'mild');
}

function harvestSoon(p: ParcelView, today: string): boolean {
  const start = p.summary?.harvest_start ?? p.summary?.next_pick?.expected ?? p.declared_harvest;
  if (!start) return false;
  const d = daysBetween(today, start);
  return d >= -7 && d <= 30;
}

export default function FarmMonitoringPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const scope = useScope();
  const [mode, setMode] = useState<Mode>('list');
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');
  const [stateFilter, setStateFilter] = useState('');
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [view, setView] = useState<'main' | 'all'>('main');
  const [fromAgriStack, setFromAgriStack] = useState<string | null>(null);
  const [parcels, setParcels] = useState<ParcelView[] | null>(null);
  const [storage, setStorage] = useState<StorageStatus | null>(null);
  const [crops, setCrops] = useState<CropOption[]>([]);
  const [cropsLoading, setCropsLoading] = useState(true);
  const [areas, setAreas] = useState<AreaOfInterest[]>([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [placeState, setPlace] = useState<DetectedPlace>(EMPTY_PLACE);
  const [locatedFor, setLocatedFor] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isAdmin = normalizeRole(user?.role) === 'super_admin';

  useEffect(() => {
    if (!loading && !user) router.replace('/login?callbackUrl=/farm-monitoring');
  }, [loading, user, router]);

  // /farm-monitoring?register=1 (sidebar "Register farms") opens the form directly.
  const openRegister = useCallback(() => { setMode('register'); setError(null); }, []);

  const loadParcels = useCallback(async () => {
    try {
      const out = await fmApi<{ parcels: ParcelView[] }>('parcels?summary=true');
      setParcels(out.parcels);
      setError(null);
    } catch (e) {
      setParcels((cur) => cur ?? []);
      setError(e instanceof Error ? e.message : 'Could not load farms');
    }
  }, []);

  useEffect(() => {
    if (!user) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads from the API when the page opens: syncing with the server is what this effect is for
    void loadParcels();
    if (isAdmin) void fmApi<StorageStatus>('storage').then(setStorage).catch(() => setStorage(null));
    void fmApi<{ crops: CropOption[] }>('crops')
      .then((out) => setCrops(out.crops))
      .catch(() => setCrops([]))
      .finally(() => setCropsLoading(false));
  }, [user, loadParcels, isAdmin]);

  // Location comes from the boundary itself: the centre of the drawn / uploaded farm.
  const boundary = areas[0] ?? null;
  const centroidKey = boundary ? `${boundary.centroid.lat.toFixed(5)},${boundary.centroid.lng.toFixed(5)}` : '';
  // No boundary, no place; locating until the place of this boundary's centre has come back.
  const place = boundary ? placeState : EMPTY_PLACE;
  const locating = Boolean(boundary) && locatedFor !== centroidKey;
  useEffect(() => {
    if (!boundary) return;
    let cancelled = false;
    void fillLocationFromCoords(boundary.centroid.lat, boundary.centroid.lng, {
      state: null,
      district: null,
      taluka: null,
      village: null,
      katha_number: '',
    })
      .then((loc) => {
        if (cancelled) return;
        setPlace({
          state: loc.state?.name ?? '',
          district: loc.district?.name ?? '',
          taluka: loc.taluka?.name ?? '',
          village: loc.village?.name ?? '',
        });
      })
      .finally(() => {
        if (!cancelled) setLocatedFor(centroidKey);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [centroidKey]);

  /** Fill the form from an AgriStack plot; whatever AgriStack lacks stays for the user to fill. */
  const fillFromAgriStack = (plot: AgriStackPlot, farmer: AgriStackFarmer) => {
    setError(null);
    if (plot.geometry) {
      const area = Math.round(geometryAreaHa(plot.geometry) * 100) / 100;
      setAreas([{
        aoi_id: `agristack-${plot.farm_id}`,
        name: `${plot.label} (AgriStack)`,
        source: 'uploaded' as AreaOfInterest['source'],
        boundary: plot.geometry,
        area_ha: plot.area_ha ?? area,
        centroid: geometryCentroid(plot.geometry),
        color: '#C6F06B',
      }]);
    } else {
      setAreas([]);
    }
    const want = plot.crop?.toLowerCase();
    const crop = want ? crops.find((c) => [c.name, ...c.aliases].some((n) => n.toLowerCase() === want))?.name ?? '' : '';
    setForm((f) => ({
      ...f,
      name: farmer.name || '',
      ref: `agristack:${farmer.farmer_id}:${plot.farm_id}`,
      crop: crop || f.crop,
      sowing: plot.sowing_date || f.sowing,
    }));
    setFromAgriStack(farmer.farmer_id);
  };

  const startMonitoring = async () => {
    setError(null);
    if (!boundary) return setError('Draw the farm boundary on the map or upload it first.');
    if (!form.crop) return setError('Choose the crop.');
    if (!form.sowing) return setError(`Enter the ${SOWING_DATE_LABELS[form.sowing_type].toLowerCase()}.`);
    if (!form.harvest) return setError('Enter the tentative harvest date.');
    if (form.harvest <= form.sowing) return setError('The harvest date must be after the sowing date.');

    setBusy('Registering the farm…');
    try {
      const farm = await postJson<ParcelView & { created?: boolean }>('parcels', {
        external_ref: form.ref || null,
        farmer_name: form.name.trim() || null,
        geometry: boundary.boundary,
        area_ha: boundary.area_ha,
        declared_crop: form.crop,
        declared_sowing: form.sowing,
        declared_harvest: form.harvest,
        sowing_type: form.sowing_type,
        state: place.state || null,
        district: place.district || null,
        taluka: place.taluka || null,
        village: place.village || null,
        source: fromAgriStack ? 'agristack' : 'farmer',
      });
      if (farm.status !== 'active') {
        const why = verdictLine(farm.verdicts?.viability) || farm.status;
        setError(`This boundary cannot be monitored: ${why}`);
        await loadParcels();
        return;
      }
      setBusy('Starting monitoring…');
      const run = await postJson<{ run_id: string }>('runs', { parcel_ids: [farm.parcel_id] });
      setAreas([]);
      setForm(EMPTY_FORM);
      setFromAgriStack(null);
      router.push(`/farm-monitoring/${farm.parcel_id}?run=${encodeURIComponent(run.run_id)}`);
    } catch (e) {
      const status = (e as { status?: number }).status;
      setError(
        status === 409
          ? 'This AgriStack plot is already registered with a different boundary.'
          : e instanceof Error
            ? e.message
            : 'Could not start monitoring'
      );
    } finally {
      setBusy(null);
    }
  };

  const today = todayIso();
  const { inScope: inPlace, inSeason } = scope;
  const located = useMemo(
    () => (parcels ?? []).filter((p) => p.status !== 'retired' && inPlace(p.lgd?.state, p.lgd?.district)),
    [parcels, inPlace]
  );
  // Farms per crop season for the top bar's season picker, then the picked season's farms.
  const { setSeasonCounts } = scope;
  useEffect(() => {
    setSeasonCounts(parcels ? countBySeason(located, seasonIdOf) : null);
    return () => setSeasonCounts(null);
  }, [parcels, located, setSeasonCounts]);
  const inScope = useMemo(() => located.filter((p) => inSeason(seasonIdOf(p))), [located, inSeason]);
  // States present in the portfolio, with farm counts, for the state filter.
  const states = useMemo(() => {
    const m = new Map<string, number>();
    for (const p of inScope) {
      const st = p.lgd?.state?.trim() || 'Unknown state';
      m.set(st, (m.get(st) ?? 0) + 1);
    }
    return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [inScope]);
  const byState = useMemo(
    () => (stateFilter ? inScope.filter((p) => (p.lgd?.state?.trim() || 'Unknown state') === stateFilter) : inScope),
    [inScope, stateFilter]
  );
  const counts = useMemo(() => ({
    all: byState.length,
    attention: byState.filter(needsLook).length,
    boundary: byState.filter((p) => p.status === 'pending_boundary').length,
    harvest: byState.filter((p) => harvestSoon(p, today)).length,
    unmonitored: byState.filter((p) => p.status === 'active' && p.summary && !p.summary.monitored).length,
  }), [byState, today]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return byState
      .filter((p) =>
        filter === 'attention' ? needsLook(p)
          : filter === 'boundary' ? p.status === 'pending_boundary'
            : filter === 'harvest' ? harvestSoon(p, today)
              : filter === 'unmonitored' ? p.status === 'active' && !!p.summary && !p.summary.monitored
                : true)
      .filter((p) => !q || [p.farm_code, p.farmer_name, p.external_ref, p.parcel_id, p.declared_crop, p.lgd?.village, p.lgd?.district]
        .some((v) => v && v.toLowerCase().includes(q)));
  }, [byState, filter, query, today]);

  const mapLayer = useMemo<GeoJSON.FeatureCollection>(() => ({
    type: 'FeatureCollection',
    features: shown
      .filter((p) => p.geometry && p.geometry.type !== 'Point')
      .map((p) => {
        const s = p.summary;
        const color = p.status === 'pending_boundary' ? PENDING_COLOR
          : s?.village_context || !s?.health ? NO_SCORE_COLOR : LOOK_STYLE[s.health]?.color ?? NO_SCORE_COLOR;
        return {
          type: 'Feature' as const,
          geometry: p.geometry,
          properties: {
            field_id: p.parcel_id,
            crop: [farmName(p), p.declared_crop].filter(Boolean).join(' · ') || 'Farm',
            color,
            area_ha: p.area_ha ?? undefined,
            status: s?.stage ? sentenceCase(s.stage) : p.status === 'pending_boundary' ? 'Boundary to confirm' : undefined,
            stress: s?.village_context ? 'village context only' : s?.health ? LOOK_STYLE[s.health]?.label : undefined,
          },
        };
      }),
  }), [shown]);

  const main = useMemo(() => mainArea(shown), [shown]);
  const mappable = useMemo(
    () => shown.map((p) => geomBounds(p.geometry as GeoJSON.Geometry | undefined)).filter((b): b is Bounds => b != null),
    [shown]
  );
  const allBounds = useMemo(() => mergeBounds(mappable), [mappable]);
  const spread = main.count > 0 && main.count < mappable.length;
  const focusBounds = mode !== 'list' ? null : view === 'all' || !spread ? allBounds : main.bounds;

  const area = inScope.reduce((sum, p) => sum + (typeof p.area_ha === 'number' ? p.area_ha : 0), 0);
  const monitored = inScope.filter((p) => p.summary?.monitored).length;
  const healthy = inScope.filter((p) => p.summary?.health === 'healthy').length;
  const stressed = inScope.filter((p) => p.summary?.health && p.summary.health !== 'healthy').length;
  const riskOpen = inScope.reduce((n, p) => n + (p.summary?.risk_windows_open ?? 0), 0);
  const riskSeason = inScope.reduce((n, p) => n + (p.summary?.risk_windows_season ?? 0), 0);
  const hasSummary = inScope.some((p) => p.summary !== undefined);

  if (loading || !user) {
    return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>;
  }

  return (
    <div className="flex flex-col gap-5 px-4 py-6 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">Farm Monitoring · {scope.label} · every 5 days</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">
            {mode === 'register' ? 'Register a farm' : 'Farm portfolio'}
          </h1>
        </div>
        <div className="flex flex-wrap gap-2">
          {mode === 'list' ? (
            <button type="button" className={BTN_PRIMARY} onClick={() => { setMode('register'); setError(null); }}>Register farms</button>
          ) : (
            <button type="button" className={BTN_SECONDARY} onClick={() => { setMode('list'); setError(null); setAreas([]); setFromAgriStack(null); router.replace('/farm-monitoring', { scroll: false }); }}>
              ← Back to farms
            </button>
          )}
        </div>
      </div>

      {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}
      {busy && <p className="rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">{busy}</p>}
      {mode === 'list' && <BoundaryReviewsBanner />}

      {mode === 'list' && (
        <section aria-label="Summary" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
          <Stat label="Farms" value={parcels ? String(inScope.length) : '–'} hint={area > 0 ? formatHa(area) : undefined} />
          <Stat label="Monitored" value={parcels ? String(monitored) : '–'} hint={counts.boundary ? `${counts.boundary} boundary to confirm` : 'with a season state'} />
          <Stat label="Healthy" value={parcels && hasSummary ? String(healthy) : '–'} tone="ok"
                hint={hasSummary ? `${stressed} under stress` : 'needs the summary service'} />
          <Stat label="Risk windows open" value={parcels && hasSummary ? String(riskOpen) : '–'} tone={riskOpen ? 'warn' : undefined}
                hint={hasSummary ? `${riskSeason} this season` : undefined} />
          <Stat label="Harvest next 30 days" value={parcels ? String(counts.harvest) : '–'} hint="forecast window or declared" />
        </section>
      )}

      <Suspense fallback={null}><RegisterParam onRegister={openRegister} /></Suspense>

      {mode === 'register' && (
        <AgriStackImportBar
          onPick={fillFromAgriStack}
          pickLabel="Fill the form"
          description="Have the farmer's AgriStack ID? Fetch the plot boundary, village and crop, then fill in whatever is missing."
        />
      )}

      <div className={mode === 'register' ? 'flex flex-wrap items-start gap-4' : 'grid gap-4 xl:grid-cols-2'}>
        <section aria-label="Map"
                 className={mode === 'register'
                   ? 'relative min-w-0 flex-[1_1_420px] overflow-hidden rounded-[14px] border border-rule bg-card lg:sticky lg:top-4'
                   : 'relative flex min-w-0 flex-col overflow-hidden rounded-[14px] border border-rule-strong bg-card xl:h-[680px]'}>
          {mode === 'list' && (
            <div className="flex items-center justify-between gap-3 border-b border-rule px-4 py-3">
              <div className="min-w-0">
                <h2 className="text-[16px] font-semibold text-ink">Farm map</h2>
                <p className="text-[12px] text-ink-muted">
                  {mappable.length} farm{mappable.length === 1 ? '' : 's'} on the map{stateFilter ? ` · ${stateFilter}` : ''} · coloured by crop health · click a farm to open it
                </p>
              </div>
            </div>
          )}
          <AoiMap
            areas={areas}
            onAreasChange={mode === 'register' ? (a) => setAreas(a.slice(-1)) : () => undefined}
            resultLayer={mode === 'list' ? mapLayer : null}
            selectedFieldId={hoverId}
            onFieldClick={(props) => {
              const id = String(props.field_id ?? '');
              if (id && mode === 'list') router.push(`/farm-monitoring/${id}`);
            }}
            readOnly={mode !== 'register'}
            fitToResult
            focusBounds={focusBounds}
            pins={mode === 'list'}
            heightClass={mode === 'register' ? 'h-[440px] lg:h-[calc(100vh-8rem)] lg:max-h-[760px]' : 'h-[460px] xl:h-full xl:min-h-0 xl:flex-1'}
            overlay={mode === 'list' ? <MapLegend /> : undefined}
            toolbar={mode === 'list' && spread ? (
              <div className="flex rounded-[9px] bg-shell/90 p-[3px] text-[12px] shadow-raised">
                {([['main', `Main area · ${main.count}`], ['all', `All farms · ${mappable.length}`]] as const).map(([k, label]) => (
                  <button key={k} type="button" aria-pressed={view === k} onClick={() => setView(k)}
                          className={`h-7 rounded-[7px] px-2.5 ${view === k ? 'bg-brand font-semibold text-brand-ink' : 'text-shell-ink hover:text-white'}`}>
                    {label}
                  </button>
                ))}
              </div>
            ) : undefined}
          />
        </section>

        {mode === 'list' ? (
          <section aria-label="Farms" className="flex h-[680px] min-w-0 flex-col overflow-hidden rounded-[14px] border border-rule-strong bg-card">
            <div className="flex flex-wrap items-center gap-2 border-b border-rule px-4 py-3">
              <div className="mr-auto min-w-0">
                <h2 className="text-[16px] font-semibold text-ink">Farms</h2>
                <p className="text-[12px] text-ink-muted">{shown.length} of {inScope.length} shown · click a row to open the farm</p>
              </div>
              <label className="flex h-9 items-center gap-1.5 rounded-lg border border-rule-strong bg-card pl-3 pr-1 text-[13px]">
                <span className="text-ink-muted">State</span>
                <select value={stateFilter} onChange={(e) => setStateFilter(e.target.value)} aria-label="Filter by state"
                        className="h-8 max-w-[170px] bg-transparent pr-1 font-medium text-ink outline-none">
                  <option value="">All states ({inScope.length})</option>
                  {states.map(([st, n]) => <option key={st} value={st}>{st} ({n})</option>)}
                </select>
              </label>
              <label className="flex h-9 w-[200px] items-center rounded-lg border border-rule-strong bg-paper-raised px-3">
                <span className="sr-only">Search farms</span>
                <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search farm, farmer, crop, village"
                       className="w-full bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-muted" />
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 border-b border-rule-soft bg-paper-raised px-4 py-2">
              {([
                ['all', 'All'], ['attention', 'Needs a look'], ['boundary', 'Boundary to confirm'],
                ['harvest', 'Harvest soon'], ['unmonitored', 'Not monitored'],
              ] as Array<[Filter, string]>).map(([key, label]) => (
                <button key={key} type="button" aria-pressed={filter === key} onClick={() => setFilter(key)}
                        className={`h-7 rounded-full border px-2.5 text-[12px] ${filter === key ? 'border-ink bg-ink text-white' : 'border-rule-strong bg-card text-ink-2 hover:border-ink-muted'}`}>
                  {label} <span className={filter === key ? 'text-white/70' : 'text-ink-muted'}>{counts[key]}</span>
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 overflow-auto">
              <table className="w-full min-w-[620px] table-fixed border-collapse text-[13px]">
                <colgroup>
                  <col className="w-[27%]" /><col className="w-[25%]" /><col className="w-[17%]" /><col className="w-[14%]" /><col className="w-[17%]" />
                </colgroup>
                <thead className="sticky top-0 z-[1] bg-card shadow-[inset_0_-1px_0_#C9D2CD]">
                  <tr className="label-mono text-left text-[10px]">
                    <th className="px-4 py-2.5 font-medium">Farm</th>
                    <th className="px-3 py-2.5 font-medium">Crop · stage</th>
                    <th className="px-3 py-2.5 font-medium">Health</th>
                    <th className="px-3 py-2.5 font-medium">Risk windows</th>
                    <th className="px-3 py-2.5 font-medium">Last clear pass</th>
                  </tr>
                </thead>
                <tbody>
                  {parcels === null ? (
                    <tr><td colSpan={5} className="px-4 py-8 text-center text-ink-muted">Loading farms…</td></tr>
                  ) : shown.length === 0 ? (
                    <tr><td colSpan={5} className="px-4 py-10 text-center text-ink-2">
                      {inScope.length === 0
                        ? <>No farms in {scope.label} yet. <button type="button" className="text-accent hover:underline" onClick={() => setMode('register')}>Register a farm</button> by drawing it or from AgriStack.</>
                        : 'No farms match this filter.'}
                    </td></tr>
                  ) : shown.map((p) => (
                    <FarmRow key={p.parcel_id} p={p} today={today} onHover={setHoverId}
                             onOpen={() => router.push(`/farm-monitoring/${encodeURIComponent(p.parcel_id)}`)} />
                  ))}
                </tbody>
              </table>
            </div>
            <p className="border-t border-rule-soft px-4 py-3 text-xs text-ink-muted">
              Risk windows are stage × weather conditions that favour a pest or disease. They are not detections.
              {isAdmin && storage ? ` · Records: ${storage.records} · imagery: ${storage.rasters}` : ''}
            </p>
          </section>
        ) : (
          <RegisterPanel
            boundary={boundary}
            areas={areas}
            setAreas={setAreas}
            place={place}
            setPlace={setPlace}
            locating={locating}
            form={form}
            setForm={setForm}
            crops={crops}
            cropsLoading={cropsLoading}
            busy={!!busy}
            onSubmit={() => void startMonitoring()}
          />
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ parts */

/** Opens the register form whenever the URL carries ?register=1 (also on client-side navigation). */
function RegisterParam({ onRegister }: { onRegister: () => void }) {
  const params = useSearchParams();
  const want = params.get('register');
  useEffect(() => {
    if (want) onRegister();
  }, [want, onRegister]);
  return null;
}

function Stat({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: 'ok' | 'warn' }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-rule bg-card px-4 py-3.5">
      <span className="label-mono">{label}</span>
      <span className={`font-display tabular text-[26px] font-semibold leading-tight ${tone === 'ok' ? 'text-ok' : tone === 'warn' ? 'text-accent-gold' : 'text-ink'}`}>{value}</span>
      {hint && <span className="text-xs text-ink-muted">{hint}</span>}
    </div>
  );
}

function FarmRow({ p, today, onHover, onOpen }: {
  p: ParcelView; today: string; onHover: (id: string | null) => void; onOpen: () => void;
}) {
  const s = p.summary;
  const href = `/farm-monitoring/${encodeURIComponent(p.parcel_id)}`;
  const place = [p.lgd?.village, p.lgd?.district].filter(Boolean).join(', ');
  const pick = s?.next_pick;
  const stageLine = p.status === 'pending_boundary'
    ? 'Not monitored yet'
    : s?.stage
      ? `${sentenceCase(s.stage)}${pick ? ` · pick ${pick.pick} on ${fmtDate(pick.expected, false)}` : s.das != null ? ` · DAS ${s.das}` : ''}`
      : s && !s.monitored ? 'Waiting for first run' : '—';
  const lastPass = s?.last_clear_observation;
  const stale = lastPass ? daysBetween(lastPass, today) > 20 : false;

  return (
    <tr className="cursor-pointer border-b border-rule-soft hover:bg-paper-raised"
        onClick={(e) => { if (!(e.target as HTMLElement).closest('a')) onOpen(); }}
        onMouseEnter={() => onHover(p.parcel_id)} onMouseLeave={() => onHover(null)}>
      <td className="truncate px-4 py-2.5">
        <Link href={href} className="font-semibold text-ink hover:underline">{farmName(p)}</Link>
        <div className="mt-0.5 truncate text-xs text-ink-muted">
          {[p.farmer_name, place, p.area_ha != null ? formatHa(p.area_ha) : null].filter(Boolean).join(' · ') || '—'}
        </div>
      </td>
      <td className="px-3 py-2.5">
        <div className="truncate">{p.declared_crop || '—'}</div>
        <div className="mt-0.5 truncate text-xs text-ink-muted" title={stageLine}>{stageLine}</div>
      </td>
      <td className="px-3 py-2.5">
        {p.status !== 'active' ? <StatusBadge status={p.status} />
          : s === undefined ? <span className="text-ink-muted">—</span>
            : <HealthPill health={s?.health} villageContext={s?.village_context} monitored={!!s?.monitored} />}
        {s?.boundary?.status && s.boundary.status !== 'consistent' && BOUNDARY_FINDINGS.has(s.boundary.status) && (
          <div className="mt-1"><BoundaryStatusChip status={s.boundary.status} stage={s.boundary.review_stage} /></div>
        )}
      </td>
      <td className="px-3 py-2.5">
        {s ? (
          <>
            <span className={`font-display tabular font-semibold ${s.risk_windows_open ? 'text-bad' : 'text-ink'}`}>
              {s.risk_windows_open ? `${s.risk_windows_open} open` : 'None open'}
            </span>
            <div className="mt-0.5 whitespace-nowrap text-xs text-ink-muted">{s.risk_windows_season} this season</div>
          </>
        ) : <span className="text-ink-muted">—</span>}
      </td>
      <td className={`px-3 py-2.5 ${stale ? 'text-warn' : 'text-ink-2'}`}>
        {lastPass ? fmtDate(lastPass, false) : '—'}
        {stale && <div className="mt-0.5 whitespace-nowrap text-xs">{daysBetween(lastPass!, today)} days, no clear image</div>}
      </td>
    </tr>
  );
}

function MapLegend() {
  const rows: Array<[string, string, boolean?]> = [
    ['Healthy', LOOK_STYLE.healthy.color],
    ['Mild stress', LOOK_STYLE.mild.color],
    ['Moderate stress', LOOK_STYLE.moderate.color],
    ['Severe stress', LOOK_STYLE.severe.color],
    ['No score yet / small plot', NO_SCORE_COLOR],
    ['Boundary to confirm', PENDING_COLOR],
  ];
  return (
    <div className="rounded-[10px] bg-shell/90 px-3 py-2 text-white shadow-raised">
      <p className="label-mono mb-1.5 text-[10px] text-brand">Crop health</p>
      <div className="flex flex-col gap-1">
        {rows.map(([label, color]) => (
          <span key={label} className="flex items-center gap-1.5 text-[11px]">
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />
            {label}
          </span>
        ))}
      </div>
    </div>
  );
}

function RegisterPanel({
  boundary, areas, setAreas, place, setPlace, locating, form, setForm, crops, cropsLoading, busy, onSubmit,
}: {
  boundary: AreaOfInterest | null;
  areas: AreaOfInterest[];
  setAreas: (a: AreaOfInterest[]) => void;
  place: DetectedPlace;
  setPlace: (p: DetectedPlace) => void;
  locating: boolean;
  form: typeof EMPTY_FORM;
  setForm: (f: typeof EMPTY_FORM) => void;
  crops: CropOption[];
  cropsLoading: boolean;
  busy: boolean;
  onSubmit: () => void;
}) {
  return (
    <section aria-label="Register a farm" className="flex min-w-0 flex-[1_1_380px] flex-col gap-4 rounded-[14px] border border-rule bg-card p-5">
      <div className="flex flex-col gap-1">
        <span className="label-mono">Step 1 · boundary</span>
        <p className="text-[13px] text-ink-2">
          Draw the farm on the map (tools at the top right) or upload its boundary. The village is read from the boundary.
        </p>
      </div>
      <AoiUpload areas={areas} onAreasChange={(a) => setAreas(a.slice(-1))} />
      {boundary && (
        <div className="flex flex-col gap-0.5 rounded-[10px] bg-ok-bg px-3 py-2.5 text-[13px] text-ink-2">
          <p>Boundary <b className="text-ink">{boundary.name}</b> · {formatHa(boundary.area_ha)}</p>
          <p className="text-ink-muted">
            {locating
              ? 'Finding the village…'
              : place.village || place.state
                ? `Location: ${[place.village, place.district, place.state].filter(Boolean).join(', ')}`
                : 'Location not found; type it below.'}
          </p>
        </div>
      )}

      <div className="flex flex-col gap-1 border-t border-rule-soft pt-4">
        <span className="label-mono">Step 2 · crop and dates</span>
      </div>
      <Field label="Farmer name (optional)" value={form.name} onChange={(v) => setForm({ ...form, name: v })} placeholder="e.g. Ramesh Patel" />
      <p className="-mt-2 text-[12px] text-ink-muted">The farm gets a code from its state, such as TG_Farm_001. You can add or change the farmer&apos;s name later.</p>
      <label className="flex flex-col gap-1.5">
        <span className="text-xs text-ink-2">Crop</span>
        <CropSelect crops={crops} loading={cropsLoading} value={form.crop} onChange={(crop) => setForm({ ...form, crop })} />
      </label>
      <label className="flex flex-col gap-1.5">
        <span className="text-xs text-ink-2">Sowing type</span>
        <select
          value={form.sowing_type}
          onChange={(e) => setForm({ ...form, sowing_type: e.target.value as SowingType })}
          className="h-10 rounded-lg border border-rule-strong bg-card px-2.5 text-sm text-ink"
        >
          {(Object.keys(SOWING_TYPE_LABELS) as SowingType[]).map((k) => (
            <option key={k} value={k}>{SOWING_TYPE_LABELS[k]}</option>
          ))}
        </select>
      </label>
      <div className="grid grid-cols-2 gap-3">
        <Field label={SOWING_DATE_LABELS[form.sowing_type]} type="date" value={form.sowing} onChange={(v) => setForm({ ...form, sowing: v })} />
        <Field label="Tentative harvest" type="date" value={form.harvest} min={form.sowing || undefined}
               onChange={(v) => setForm({ ...form, harvest: v })} />
      </div>
      {boundary && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="Village" value={place.village} onChange={(v) => setPlace({ ...place, village: v })} />
          <Field label="State" value={place.state} onChange={(v) => setPlace({ ...place, state: v })} />
        </div>
      )}
      <button type="button" onClick={onSubmit} disabled={busy || locating} className={`${BTN_PRIMARY} h-11 w-full`}>
        Start monitoring
      </button>
      <p className="text-xs leading-relaxed text-ink-muted">
        The farm is followed from sowing to harvest: satellite indices every clear pass, crop stress against nearby farms,
        nutrient status, pest and disease risk windows and weather.
      </p>
    </section>
  );
}

function Field({
  label, value, onChange, type = 'text', placeholder, min,
}: {
  label: string; value: string; onChange: (v: string) => void; type?: string; placeholder?: string; min?: string;
}) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs text-ink-2">{label}</span>
      <input
        type={type}
        value={value}
        min={min}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="h-10 rounded-lg border border-rule-strong bg-card px-2.5 text-sm text-ink placeholder:text-ink-muted"
      />
    </label>
  );
}
