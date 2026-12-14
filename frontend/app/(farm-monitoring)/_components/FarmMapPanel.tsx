'use client';

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AoiMap, type MapHover } from '../../(classification-monitoring)/classification/components/AoiMap';
import { rasterPreviewUrl, rasterValuesUrl } from '../_lib/api';
import type { Frame, ParcelView, RasterLegend, StressLook, ValueGrid } from '../_lib/types';
import type { ChartMark, StageBand } from './charts';
import { Field3D } from './Field3D';
import { LOOK_STYLE, daysBetween, farmName, sentenceCase } from './ui';

export const INDEX_OPTIONS: Array<{ key: string; label: string; short: string; help: string }> = [
  { key: 'ndvi', label: 'Crop vigour (NDVI)', short: 'Crop vigour', help: 'Canopy greenness and biomass (NDVI)' },
  { key: 'ndre', label: 'Chlorophyll (NDRE)', short: 'Chlorophyll', help: 'Red-edge chlorophyll (NDRE) compared across the field; most useful mid to late season. Not a nitrogen test' },
  { key: 'ndmi', label: 'Canopy moisture (NDMI)', short: 'Moisture', help: 'Moisture in the canopy and soil surface (NDMI): brown is dry, blue is wet' },
  { key: 'ndwi', label: 'Surface water (NDWI)', short: 'Surface water', help: 'Surface water (NDWI): flooding, waterlogging and irrigation events' },
  { key: 'anomaly', label: 'Growth vs expected (anomaly)', short: 'Growth vs expected', help: 'NDVI against the expected crop growth at the same crop age (z-score)' },
  { key: 'stress_class', label: 'Stress map', short: 'Stress map', help: 'Stress class per pixel against the expected crop growth' },
  { key: 'vh', label: 'Biomass (radar, through cloud)', short: 'Biomass (radar)', help: 'Radar echo from leaves and stems: higher means more crop mass. Radar sees through cloud, so it keeps the record going in the monsoon (Sentinel-1 VH)' },
  { key: 'vv', label: 'Soil wetness (radar, through cloud)', short: 'Soil wetness (radar)', help: 'Radar echo from the ground: higher means wetter soil or rougher, denser cover; very low means standing water. Works through cloud (Sentinel-1 VV)' },
];

const loaded = new Set<string>();
const grids = new Map<string, Promise<ValueGrid | null>>();

function preload(url: string): Promise<void> {
  if (loaded.has(url)) return Promise.resolve();
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      loaded.add(url);
      resolve();
    };
    img.onerror = () => resolve();
    img.src = url;
  });
}

function loadGrid(url: string): Promise<ValueGrid | null> {
  if (!grids.has(url)) {
    grids.set(url, fetch(url, { credentials: 'include' }).then((r) => (r.ok ? r.json() : null)).catch(() => null));
  }
  return grids.get(url)!;
}

const R = 6378137;
function toMercator(lat: number, lng: number): [number, number] {
  return [(R * lng * Math.PI) / 180, R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))];
}

function sample(grid: ValueGrid, lat: number, lng: number): number | null {
  const [x, y] = toMercator(lat, lng);
  const [left, bottom, right, top] = grid.bounds_3857;
  if (x < left || x > right || y < bottom || y > top) return null;
  const col = Math.min(grid.width - 1, Math.floor(((x - left) / (right - left)) * grid.width));
  const row = Math.min(grid.height - 1, Math.floor(((top - y) / (top - bottom)) * grid.height));
  return grid.values[row * grid.width + col] ?? null;
}

export function classOf(legend: RasterLegend | undefined, v: number | null | undefined) {
  if (!legend || v == null) return null;
  if (legend.kind === 'classes') return legend.classes.find((c) => c.value === Math.round(v)) ?? null;
  let out = legend.classes[0];
  for (const c of legend.classes) if (c.min == null || v >= c.min) out = c;
  return out;
}

export function fmtValue(product: string, v: number, legend?: RasterLegend): string {
  if (legend?.kind === 'classes') return classOf(legend, v)?.label ?? String(v);
  if (product === 'vh' || product === 'vv') return `${v.toFixed(1)} dB`;
  if (product === 'anomaly') return `z ${v >= 0 ? '+' : ''}${v.toFixed(1)}`;
  return v.toFixed(2);
}

/** One pixel against the farm average, in the layer's own units ("0.06 above the farm average"). */
function vsAverage(product: string, v: number, mean: number, legend?: RasterLegend): string {
  const d = v - mean;
  const tol = product === 'vh' || product === 'vv' ? 0.5 : product === 'anomaly' ? 0.2 : 0.02;
  if (Math.abs(d) < tol) return 'Same as the farm average';
  const size = product === 'vh' || product === 'vv' ? `${Math.abs(d).toFixed(1)} dB`
    : product === 'anomaly' ? Math.abs(d).toFixed(1) : Math.abs(d).toFixed(2);
  return `${size} ${d > 0 ? 'above' : 'below'} the farm average (${fmtValue(product, mean, legend)})`;
}

function shortDate(iso: string, year = true): string {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  const base = `${d.getUTCDate()} ${d.toLocaleString('en-IN', { month: 'short', timeZone: 'UTC' })}`;
  return year ? `${base} ${d.getUTCFullYear()}` : base;
}

/**
 * Farm map: index pills, the farm value at the chosen date, hover values,
 * a compact legend, and the season timeline that picks the date for the
 * whole page (map, charts and pass log follow it).
 */
export function FarmMapPanel({
  farm, frames, legends, looks, product, onProduct, date, onDate, loading, bands, seasonEnd,
}: {
  farm: ParcelView | null;
  frames: Frame[];
  legends: Record<string, RasterLegend>;
  looks: StressLook[];
  product: string;
  onProduct: (p: string) => void;
  date: string | null;
  onDate: (d: string) => void;
  loading: boolean;
  bands: StageBand[];
  marks: ChartMark[];
  seasonEnd?: string | null;
}) {
  const [opacity, setOpacity] = useState(1);
  // The last image and value grid that finished loading; they stay on screen until the next is ready.
  const [readyUrl, setReadyUrl] = useState<string | null>(null);
  const [lastGrid, setGrid] = useState<ValueGrid | null>(null);
  const [hover, setHover] = useState<MapHover | null>(null);
  const [view, setView] = useState<'map' | '3d'>('map');

  const byProduct = useMemo(() => {
    const out: Record<string, Frame[]> = {};
    for (const f of frames) (out[f.product] ||= []).push(f);
    for (const k of Object.keys(out)) out[k].sort((a, b) => (a.observed_on < b.observed_on ? -1 : 1));
    return out;
  }, [frames]);
  const lookByDate = useMemo(() => new Map(looks.map((l) => [l.date, l])), [looks]);

  const list = useMemo(() => byProduct[product] ?? [], [byProduct, product]);
  // The chosen date, or the nearest date this index has (radar and optical passes differ).
  const frame = useMemo(() => {
    if (!list.length) return null;
    if (!date) return list[list.length - 1];
    const t = Date.parse(date);
    return list.reduce((best, f) =>
      Math.abs(Date.parse(f.observed_on) - t) < Math.abs(Date.parse(best.observed_on) - t) ? f : best, list[0]);
  }, [list, date]);
  const at = frame ? list.indexOf(frame) : -1;
  const url = frame && farm ? rasterPreviewUrl(farm.parcel_id, frame.raster_id) : null;
  const legend = legends[product];
  const das = (iso: string) => (farm?.declared_sowing ? daysBetween(farm.declared_sowing, iso) : null);

  // A frame is shown once its PNG is cached, so stepping never flashes an empty map;
  // neighbouring dates and the hover grid load in the background.
  const shownUrl = url && farm && frame ? readyUrl : null;
  const grid = url && farm && frame ? lastGrid : null;
  const busy = Boolean(url && farm && frame) && readyUrl !== url;
  useEffect(() => {
    if (!url || !farm || !frame) return;
    let live = true;
    void preload(url).then(() => {
      if (!live) return;
      setReadyUrl(url);
      for (const n of [at - 1, at + 1, at + 2]) {
        if (list[n]) void preload(rasterPreviewUrl(farm.parcel_id, list[n].raster_id));
      }
    });
    void loadGrid(rasterValuesUrl(farm.parcel_id, frame.raster_id)).then((g) => live && setGrid(g));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  const layer = useMemo<GeoJSON.FeatureCollection | null>(
    () =>
      farm && farm.geometry?.type !== 'Point'
        ? { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: farm.geometry,
            // The hover box below describes the farm and the pixel; no Leaflet label on top of it.
            properties: { field_id: farm.parcel_id, crop: farm.declared_crop || 'farm', name: farmName(farm), tooltip: false } }] }
        : null,
    [farm]
  );

  const step = (d: number) => {
    const n = list[at + d];
    if (n) onDate(n.observed_on);
  };
  const mean = frame?.stats?.mean;
  const meanClass = classOf(legend, mean);
  const shareTop = frame?.stats?.class_share
    ? Object.entries(frame.stats.class_share).sort((a, b) => b[1] - a[1])[0] : null;
  const look = frame ? lookByDate.get(frame.observed_on) : undefined;
  const opt = INDEX_OPTIONS.find((o) => o.key === product);
  const hv = hover && grid ? sample(grid, hover.lat, hover.lng) : null;
  const hvClass = classOf(legend, hv);
  const available = INDEX_OPTIONS.filter((o) => byProduct[o.key]?.length);

  const pills = available.length > 0 && (
    <IndexPicker options={available} value={product} onChange={onProduct} />
  );

  const legendBox = legend && (
    <div className="max-w-[260px] rounded-[10px] bg-shell/90 px-3 py-2 text-white shadow-raised">
      <p className="label-mono mb-1.5 text-[10px] text-shell-ink">{opt?.short ?? product}</p>
      <div className="flex flex-col gap-1">
        {legend.classes.map((c) => (
          <span key={c.label} className="flex items-center gap-1.5 text-[11px]" title={c.meaning}>
            <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: c.color }} />
            <span className="truncate">{c.label}</span>
            {legend.kind === 'ramp' && (
              <span className="ml-auto pl-2 font-mono text-[10px] text-shell-muted">
                {c.min == null ? `< ${c.max}` : c.max == null ? `≥ ${c.min}` : `${c.min}–${c.max}`}
              </span>
            )}
          </span>
        ))}
        <span className="flex items-center gap-1.5 text-[11px] text-shell-ink">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: legend.no_data }} />
          Cloud / no data
        </span>
      </div>
    </div>
  );

  const prev = at > 0 ? list[at - 1] : null;
  const next = at >= 0 && at < list.length - 1 ? list[at + 1] : null;
  const MAP_H = 'h-[440px] lg:h-[520px]';
  // An image's stored stage is the stage of the run that archived it, so it is only a fallback
  // for backends without a stage calendar.
  const stageOf = (f: Frame) => (bands.length
    ? bands.find((b) => f.observed_on >= b.start && f.observed_on <= b.end)?.label ?? null
    : f.stage || null);

  return (
    <section aria-label="Satellite map" tabIndex={-1}
             onKeyDown={(e) => {
               if ((e.target as HTMLElement).closest('input,select,textarea')) return;
               if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
               if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
             }}
             className="flex min-w-0 flex-col overflow-hidden rounded-[14px] bg-shell outline-none">
      <DateStrip
        frames={list}
        current={frame}
        onPick={onDate}
        stageOf={stageOf}
        das={das}
        look={look?.class ? (LOOK_STYLE[look.class]?.label ?? null) : null}
        view={view}
        onView={setView}
        seasonEnd={seasonEnd}
      />

      <div className="relative">
        {view === 'map' ? (
          <AoiMap
            areas={[]}
            onAreasChange={() => undefined}
            resultLayer={layer}
            readOnly
            fitToResult
            heightClass={MAP_H}
            toolbar={pills || undefined}
            overlay={legendBox || undefined}
            onHover={setHover}
            rasterOverlay={shownUrl && frame?.bounds ? { url: shownUrl, bounds: frame.bounds, opacity } : null}
          />
        ) : (
          <div className="relative">
            <Field3D grid={grid} legend={legend} product={product} heightClass={MAP_H} loading={busy || loading} />
            <div className="absolute right-3 top-3 z-[1100]">{pills}</div>
            <div className="absolute bottom-7 right-3 z-[1000]">{legendBox}</div>
          </div>
        )}

        {/* Farm value at the chosen date */}
        {frame && !loading && (
          <div className={`pointer-events-none absolute top-3 z-[1100] rounded-[10px] bg-shell/90 px-3 py-2 text-white shadow-raised ${view === 'map' ? 'left-14' : 'left-3'}`}>
            <p className="label-mono text-[10px] text-brand">{legend?.kind === 'classes' ? 'Most of the field' : 'Farm average'}</p>
            <p className="font-display tabular text-xl font-semibold">
              {legend?.kind === 'classes'
                ? (shareTop ? `${classOf(legend, Number(shareTop[0]))?.label ?? '—'} on ${Math.round(shareTop[1] * 100)}%` : '—')
                : <>{opt?.short} {mean != null ? fmtValue(product, mean, legend) : '—'}</>}
              {meanClass && legend?.kind !== 'classes' && <span className="ml-1.5 text-sm font-medium text-shell-ink">{meanClass.label}</span>}
            </p>
            {frame.imputed && (
              <p className="mt-1 flex items-center gap-1.5 text-[11.5px] font-medium text-[#F2B8A0]">
                <span aria-hidden className="grid h-4 w-4 place-items-center rounded-full bg-[#F2B8A0] text-[10px] font-bold text-shell">≈</span>
                Cloudy · estimated value
              </p>
            )}
          </div>
        )}

        {/* Step through the dates from the middle of the map */}
        <StepButton side="left" target={prev} onClick={() => step(-1)} />
        <StepButton side="right" target={next} onClick={() => step(1)} />

        {/* Hover value: this 10 m cell against the farm average, on the crop stage of that date */}
        {view === 'map' && hover && hv != null && frame && (
          <div
            className="pointer-events-none absolute z-[1150] flex max-w-[280px] flex-col gap-0.5 rounded-lg bg-shell/95 px-3 py-2 text-[11.5px] text-white shadow-overlay"
            style={{ left: hover.x + 14, top: hover.y + 14 }}
          >
            <p className="truncate text-[10.5px] text-shell-muted">
              {[farmName(farm), farm?.declared_crop ? sentenceCase(farm.declared_crop) : null,
                farm?.area_ha != null ? `${farm.area_ha.toFixed(2)} ha` : null].filter(Boolean).join(' · ')}
            </p>
            <p className="flex items-center gap-1.5 text-[13px] font-semibold">
              {hvClass && <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: hvClass.color }} />}
              {opt?.short} {fmtValue(product, hv, legend)}{hvClass && legend?.kind !== 'classes' ? ` · ${hvClass.label}` : ''}
            </p>
            {hvClass?.meaning && <p className="text-shell-ink">{hvClass.meaning}</p>}
            {legend?.kind !== 'classes' && mean != null && (
              <p className="text-shell-ink">{vsAverage(product, hv, mean, legend)}</p>
            )}
            <p className="text-shell-muted">
              {[shortDate(frame.observed_on), das(frame.observed_on) != null ? `day ${das(frame.observed_on)}` : null,
                stageOf(frame) ? sentenceCase(stageOf(frame)!) : null].filter(Boolean).join(' · ')}
            </p>
          </div>
        )}

        {(busy || loading) && (
          <div className="pointer-events-none absolute left-1/2 top-16 z-[1100] flex -translate-x-1/2 items-center gap-2 rounded-full bg-card/95 px-3 py-1 text-xs text-ink-2 shadow-raised">
            <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-accent border-t-transparent" />
            {loading ? 'Loading satellite images…' : 'Loading image…'}
          </div>
        )}
        {!loading && !list.length && (
          <p className="pointer-events-none absolute left-1/2 top-16 z-[1100] -translate-x-1/2 rounded-full bg-card/95 px-3 py-1 text-xs text-ink-2 shadow-raised">
            No satellite images yet
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <p className="min-w-0 flex-1 text-xs leading-relaxed text-shell-ink">{opt?.help}</p>
        {view === 'map' ? (
          <label className="flex items-center gap-2 text-xs text-shell-ink">
            Opacity
            <input type="range" min={0.3} max={1} step={0.1} value={opacity} onChange={(e) => setOpacity(parseFloat(e.target.value))}
                   className="accent-[#C6F06B]" />
          </label>
        ) : (
          <p className="text-[11px] text-shell-muted">Colour and height show the index per 10 m cell. It is not a plant count.</p>
        )}
      </div>
    </section>
  );
}

/** A cloudy pass in the same words everywhere: "Cloudy (12% clear) · estimated value". */
function fillText(f: Frame): string {
  const clear = f.clear_fraction != null ? ` (${Math.round(f.clear_fraction * 100)}% clear)` : '';
  return `Cloudy${clear} · estimated value`;
}

/* ------------------------------------------------------------------ date strip */

function StepButton({ side, target, onClick }: { side: 'left' | 'right'; target: Frame | null; onClick: () => void }) {
  const label = side === 'left' ? 'Previous image' : 'Next image';
  return (
    <button type="button" onClick={onClick} disabled={!target}
            aria-label={target ? `${label}: ${shortDate(target.observed_on)}` : label}
            title={target ? shortDate(target.observed_on) : undefined}
            className={`group absolute top-1/2 z-[1100] grid h-11 w-11 -translate-y-1/2 place-items-center rounded-full bg-shell/85 text-lg text-white shadow-raised ring-1 ring-white/15 transition hover:bg-brand hover:text-brand-ink disabled:pointer-events-none disabled:opacity-0 ${side === 'left' ? 'left-3' : 'right-3'}`}>
      {side === 'left' ? '‹' : '›'}
      {target && (
        <span className={`pointer-events-none absolute top-full mt-1.5 whitespace-nowrap rounded-md bg-shell/90 px-2 py-0.5 font-mono text-[10px] text-white opacity-0 transition group-hover:opacity-100 ${side === 'left' ? 'left-0' : 'right-0'}`}>
          {shortDate(target.observed_on, false)}
        </span>
      )}
    </button>
  );
}

/**
 * The dates of this index as one scrollable row, grouped by crop stage.
 * The big label on the left is the date everything on the page shows.
 */
function DateStrip({
  frames, current, onPick, stageOf, das, view, onView, seasonEnd,
}: {
  frames: Frame[];
  current: Frame | null;
  onPick: (d: string) => void;
  stageOf: (f: Frame) => string | null;
  das: (iso: string) => number | null;
  look: string | null;
  view: 'map' | '3d';
  onView: (v: 'map' | '3d') => void;
  seasonEnd?: string | null;
}) {
  const rowRef = useRef<HTMLDivElement>(null);

  // Keep the chosen date in view without scrolling the page.
  useLayoutEffect(() => {
    const row = rowRef.current;
    const el = row?.querySelector<HTMLElement>('[data-current="true"]');
    if (!row || !el) return;
    const left = el.offsetLeft - row.clientWidth / 2 + el.clientWidth / 2;
    row.scrollTo({ left: Math.max(0, left), behavior: 'smooth' });
  }, [current?.raster_id, frames.length]);

  const groups: Array<{ stage: string | null; items: Frame[] }> = [];
  for (const f of frames) {
    const st = stageOf(f);
    const g = groups[groups.length - 1];
    if (g && g.stage === st) g.items.push(f);
    else groups.push({ stage: st, items: [f] });
  }
  const d = current ? das(current.observed_on) : null;
  const clear = current?.clear_fraction;

  return (
    <div className="flex flex-col gap-2.5 border-b border-shell-line px-4 pb-3 pt-3.5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <p className="label-mono text-[10px] text-shell-muted">Image date · sets the map, charts and pass log</p>
          <p className="font-display text-[22px] font-semibold leading-tight text-white">
            {current ? shortDate(current.observed_on) : 'No images yet'}
          </p>
          {current && (
            <p className="mt-0.5 text-[13px] text-shell-ink">
              {[
                d != null ? `DAS ${d}` : null,
                stageOf(current) ? sentenceCase(stageOf(current)!) : null,
                // How clear the pass was; a cloudy one shows the index estimated from the passes around it.
                current.imputed
                  ? `Cloudy${clear != null ? ` (${Math.round(clear * 100)}% clear)` : ''}`
                  : clear != null ? `Clear (${Math.round(clear * 100)}%)` : null,
              ].filter(Boolean).join(' · ')}
            </p>
          )}
        </div>
        <div role="tablist" aria-label="View" className="flex rounded-[9px] bg-shell-2 p-[3px]">
          {([['map', 'Map'], ['3d', '3D field']] as const).map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={view === k} onClick={() => onView(k)}
                    className={`h-8 rounded-[7px] px-3 text-xs ${view === k ? 'bg-brand font-semibold text-brand-ink' : 'text-shell-ink hover:text-white'}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {frames.length > 0 && (
        <div ref={rowRef} className="relative -mx-1 flex gap-3 overflow-x-auto px-1 pb-1 [scrollbar-width:thin]">
          {groups.map((g, gi) => (
            <div key={`${g.stage}-${gi}`} className="flex shrink-0 flex-col gap-1">
              <span className="label-mono truncate text-[10px] text-shell-muted" style={{ maxWidth: Math.max(64, g.items.length * 68) }}>
                {g.stage ? sentenceCase(g.stage) : '—'}
              </span>
              <div className="flex gap-1">
                {g.items.map((f) => {
                  const on = f === current;
                  const filled = !!f.imputed;
                  return (
                    <button key={f.raster_id} type="button" data-current={on} onClick={() => onPick(f.observed_on)}
                            aria-pressed={on}
                            title={filled ? `${shortDate(f.observed_on)}: ${fillText(f)}` : undefined}
                            aria-label={filled ? `${shortDate(f.observed_on)}, cloud gaps filled` : undefined}
                            className={`relative h-9 shrink-0 rounded-[8px] px-2.5 font-mono text-[13px] tabular-nums ${filled ? 'outline-dashed outline-1 -outline-offset-2 outline-[#F2B8A0]' : ''} ${on ? 'bg-brand font-semibold text-brand-ink' : 'bg-shell-2 text-shell-ink hover:bg-shell-3 hover:text-white'}`}>
                      {shortDate(f.observed_on, false)}
                      {filled && (
                        <span aria-hidden className="absolute -right-1 -top-1 grid h-4 w-4 place-items-center rounded-full bg-[#F2B8A0] text-[10px] font-bold leading-none text-shell">
                          ≈
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
          {frames.some((f) => f.imputed) && (
            <div className="flex shrink-0 flex-col justify-end">
              <span className="flex h-9 items-center gap-1.5 whitespace-nowrap px-1 text-[11.5px] text-shell-muted">
                <span aria-hidden className="grid h-4 w-4 place-items-center rounded-full bg-[#F2B8A0] text-[10px] font-bold text-shell">≈</span>
                {frames.filter((f) => f.imputed).length} cloud-filled
              </span>
            </div>
          )}
          {seasonEnd && frames.length > 0 && seasonEnd > frames[frames.length - 1].observed_on && (
            <div className="flex shrink-0 flex-col justify-end">
              <span className="grid h-9 place-items-center rounded-[8px] border border-dashed border-shell-line px-2.5 font-mono text-[12px] text-shell-muted">
                season ends {shortDate(seasonEnd, false)}
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ index picker */

/** Map layer dropdown: the chosen index on the button, every index with what it shows in the list. */
function IndexPicker({ options, value, onChange }: {
  options: typeof INDEX_OPTIONS;
  value: string;
  onChange: (key: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const current = options.find((o) => o.key === value) ?? options[0];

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

  return (
    <div ref={boxRef} className="relative">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-haspopup="listbox" aria-expanded={open}
              className="flex h-10 min-w-[200px] items-center gap-2 rounded-[10px] bg-shell/90 pl-3 pr-2.5 text-left text-white shadow-raised ring-1 ring-white/10 hover:bg-shell">
        <span className="label-mono text-[10px] text-brand">Layer</span>
        <span className="flex-1 truncate text-[13px] font-semibold">{current?.short}</span>
        <span aria-hidden className={`text-xs text-shell-ink transition ${open ? 'rotate-180' : ''}`}>▾</span>
      </button>
      {open && (
        <ul role="listbox" aria-label="Index shown on the map"
            className="absolute right-0 top-full mt-1.5 max-h-[380px] w-[300px] overflow-y-auto rounded-[12px] bg-shell/95 p-1.5 text-white shadow-overlay ring-1 ring-white/10">
          {options.map((o) => {
            const on = o.key === value;
            return (
              <li key={o.key} role="option" aria-selected={on}>
                <button type="button" onClick={() => { onChange(o.key); setOpen(false); }}
                        className={`flex w-full flex-col rounded-[8px] px-3 py-2 text-left ${on ? 'bg-brand text-brand-ink' : 'hover:bg-white/10'}`}>
                  <span className="text-[13px] font-semibold">{o.label}</span>
                  <span className={`text-[11px] leading-snug ${on ? 'text-brand-ink/80' : 'text-shell-muted'}`}>{o.help}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
