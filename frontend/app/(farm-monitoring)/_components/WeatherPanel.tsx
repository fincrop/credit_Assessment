'use client';

import { useMemo, useState } from 'react';
import type { ParcelAlert, ParcelWeather, WeatherDay, WeatherEvent } from '../_lib/types';
import { BarChart, LineChart, SERIES, type ChartMark, type StageBand } from './charts';
import { Card, Kpi, SeverityChip, SkeletonBlock, fmtDate, titleCase } from './ui';

type Param = 'rain' | 'temp' | 'et0' | 'vpd' | 'soil';

const PARAMS: Array<{ key: Param; label: string; help: string }> = [
  { key: 'rain', label: 'Rainfall', help: 'Daily rain (mm), CHIRPS 5 km' },
  { key: 'temp', label: 'Temperature', help: 'Daily maximum and minimum (°C), ERA5-Land 9 km' },
  { key: 'et0', label: 'Evapotranspiration', help: 'Reference crop water demand (mm/day)' },
  { key: 'vpd', label: 'Air dryness (VPD)', help: 'Vapour pressure deficit (kPa): higher is drier, thirstier air' },
  { key: 'soil', label: 'Soil water', help: 'Root-zone water as a share of capacity (village water balance)' },
];

const WEATHER_ALERT_TYPES = ['heavy_rain', 'heat', 'dry_spell'];

interface EventRow {
  key: string;
  label: string;
  severity: string;
  start: string;
  end: string;
  detail: string;
  forecast: boolean;
}

/** Village weather of the season: parameter picker, its time series, and the weather events. */
export function WeatherPanel({ weather, alerts, loading, xDomain, bands, marks, bucket, water }: {
  weather: (ParcelWeather & { events?: WeatherEvent[] }) | null;
  /** The village bucket's capacity and crop coefficient, and where they came from (run knowledge). */
  bucket?: { awc_mm?: number; kc?: number; scope?: string; status?: string } | null;
  /** Water adequacy (S14) at this farm's timing, from the village water balance. */
  water?: { wrsi_pct?: number | null; mai_4w_pct?: number | null } | null;
  alerts: ParcelAlert[];
  loading: boolean;
  /** The growth chart's date range, so weather and canopy line up on one season axis. */
  xDomain?: [string, string];
  bands?: StageBand[];
  marks?: ChartMark[];
}) {
  const [param, setParam] = useState<Param>('rain');
  const observed = useMemo(() => weather?.days ?? [], [weather]);
  const lastObs = observed.length ? observed[observed.length - 1].date : undefined;
  const forecast = (weather?.forecast ?? []).filter((d) => !lastObs || d.date > lastObs);
  const all: WeatherDay[] = [...observed, ...forecast];
  const fcFrom = forecast.length ? lastObs : undefined;
  const t = weather?.totals;

  const events: EventRow[] = useMemo(() => {
    const rows: EventRow[] = (weather?.events ?? []).map((e, i) => ({
      key: `obs-${i}`, label: e.label, severity: e.severity, start: e.start, end: e.end,
      detail: `${e.type === 'dry_spell' ? `${e.value} dry days` : `${e.value} ${e.unit}`}`, forecast: false,
    }));
    for (const a of alerts.filter((x) => WEATHER_ALERT_TYPES.includes(x.type) && x.evidence?.forecast)) {
      const ev = a.evidence || {};
      const detail = ev.rain_mm != null ? `${ev.rain_mm} mm` : ev.tmax_c != null ? `${ev.tmax_c} °C` : ev.days != null ? `${ev.days} dry days` : '';
      rows.push({ key: a.alert_id, label: titleCase(a.type), severity: a.severity, start: a.starts, end: a.expires, detail, forecast: true });
    }
    return rows.sort((a, b) => (a.start < b.start ? 1 : -1));
  }, [weather, alerts]);
  const severe = events.filter((e) => e.severity === 'high');

  const conditions = useMemo(() => summary(observed, events), [observed, events]);

  return (
    <Card title="Weather on the season axis" subtitle={weather?.source ? `${weather.source}${forecast.length ? ' · with 16-day forecast' : ''}` : 'Village weather from sowing'}>
      {loading ? <SkeletonBlock lines={6} /> : !all.length ? (
        <p className="text-xs text-ink-muted">No weather yet. It arrives with the first monitoring run.</p>
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
            <Kpi label="Rain this season" value={t?.rain_mm != null ? `${t.rain_mm} mm` : '—'} hint={`${t?.rainy_days ?? 0} rainy days`} />
            <Kpi label="Avg max temp" value={t?.tmax_mean != null ? `${t.tmax_mean} °C` : '—'} hint={t?.hottest != null ? `hottest ${t.hottest} °C` : undefined} />
            <Kpi label="Avg min temp" value={t?.tmin_mean != null ? `${t.tmin_mean} °C` : '—'} hint="season average" />
            <Kpi label="Last 7 days rain" value={`${sum(observed.slice(-7).map((d) => d.rain_mm)).toFixed(1)} mm`} hint={lastObs ? `to ${fmtDate(lastObs, false)}` : undefined} />
            <Kpi label="Root-zone water" value={lastSoil(observed)}
                 hint={bucket?.awc_mm != null
                   ? `of ${bucket.awc_mm} mm capacity · ${bucket.scope === 'default' ? 'default value, no soil map yet' : bucket.scope === 'soil_map' ? 'village soil map' : bucket.scope}`
                   : 'of capacity, latest'}
                 tone={soilLow(observed) ? 'warn' : undefined} />
            <Kpi label="Water adequacy" value={water?.wrsi_pct != null ? `${Math.round(water.wrsi_pct)} %` : '—'}
                 hint={water?.mai_4w_pct != null ? `since sowing · last 4 weeks ${Math.round(water.mai_4w_pct)} %` : 'since sowing (WRSI)'}
                 tone={water?.mai_4w_pct != null && water.mai_4w_pct <= 50 ? 'bad' : water?.mai_4w_pct != null && water.mai_4w_pct <= 75 ? 'warn' : undefined} />
            <Kpi label="Weather events" value={String(events.length)} hint={severe.length ? `${severe.length} severe` : 'none severe'}
                 dot={severe.length ? '#D55E00' : events.length ? '#E69F00' : '#009E73'} />
          </div>

          <div>
            <div role="tablist" aria-label="Weather parameter" className="mb-2 inline-flex flex-wrap gap-1 rounded-[9px] bg-rule-soft p-[3px]">
              {PARAMS.map((p) => (
                <button key={p.key} type="button" role="tab" aria-selected={param === p.key} onClick={() => setParam(p.key)}
                        className={`h-8 rounded-[7px] px-3 text-xs ${param === p.key ? 'bg-card font-semibold text-ink shadow-card' : 'text-ink-2 hover:text-ink'}`}>
                  {p.label}
                </button>
              ))}
            </div>
            <p className="mb-1 text-xs text-ink-muted">{PARAMS.find((p) => p.key === param)?.help}{fcFrom ? ' · dashed / light after the last observed day is forecast' : ''}</p>
            {param === 'rain' && (
              <BarChart points={all.map((d) => ({ x: d.date, y: d.rain_mm ?? null }))} color={SERIES[0]} unit="mm" forecastFrom={fcFrom}
                        cumulative xDomain={domain(xDomain, all)} bands={bands} marks={marks} />
            )}
            {param === 'temp' && (
              <LineChart xDomain={domain(xDomain, all)} bands={bands} marks={marks} format={(v) => v.toFixed(0)} series={[
                { key: 'tmax', label: 'Max', color: SERIES[1], points: all.map((d) => ({ x: d.date, y: d.tmax ?? null })), dashedFrom: fcFrom },
                { key: 'tmin', label: 'Min', color: SERIES[0], points: all.map((d) => ({ x: d.date, y: d.tmin ?? null })), dashedFrom: fcFrom },
              ]} />
            )}
            {param === 'et0' && (
              <LineChart xDomain={domain(xDomain, all)} bands={bands} marks={marks} format={(v) => v.toFixed(1)} series={[
                { key: 'et0', label: 'ET0', color: SERIES[2], points: observed.map((d) => ({ x: d.date, y: d.et0 ?? null })) }]} />
            )}
            {param === 'vpd' && (
              <LineChart xDomain={domain(xDomain, all)} bands={bands} marks={marks} format={(v) => v.toFixed(1)} series={[
                { key: 'vpd', label: 'VPD', color: SERIES[1], points: all.map((d) => ({ x: d.date, y: d.vpd ?? null })), dashedFrom: fcFrom }]} />
            )}
            {param === 'soil' && (
              <LineChart xDomain={domain(xDomain, all)} bands={bands} marks={marks} yDomain={[0, 1]} format={(v) => `${Math.round(v * 100)}%`} series={[
                { key: 'soil', label: 'Soil water', color: SERIES[2], points: observed.map((d) => ({ x: d.date, y: d.soil_water ?? null })) }]} />
            )}
          </div>

          <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
            <div>
              <h4 className="label-mono mb-2">Conditions</h4>
              <ul className="text-[13px] text-ink-2 space-y-1.5 list-disc pl-4">
                {conditions.map((c) => <li key={c}>{c}</li>)}
              </ul>
            </div>
            <div>
              <h4 className="label-mono mb-2">
                Severe events ({severe.length}) · all events ({events.length})
              </h4>
              {!events.length ? (
                <p className="text-[11px] text-ink-muted">No heavy rain, heat or monsoon dry-spell events this season (IMD thresholds).</p>
              ) : (
                <ul className="grid sm:grid-cols-2 gap-1.5 max-h-56 overflow-y-auto">
                  {[...severe, ...events.filter((e) => e.severity !== 'high')].map((e) => (
                    <li key={e.key} className={`flex items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-xs ${e.severity === 'high' ? 'border-bad/30 bg-bad-bg/60' : 'border-rule'}`}>
                      <span className="min-w-0">
                        <b>{e.label}</b>{e.forecast ? <span className="text-ink-muted"> (forecast)</span> : null}
                        <span className="block text-ink-muted">
                          {fmtDate(e.start, false)}{e.end !== e.start ? ` → ${fmtDate(e.end, false)}` : ''}{e.detail ? ` · ${e.detail}` : ''}
                        </span>
                      </span>
                      <SeverityChip severity={e.severity} />
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-[10px] text-ink-muted mt-1">Heavy rain ≥ 64.5 mm/day (very heavy ≥ 115.6), heat ≥ 40 °C (severe ≥ 45), dry spell ≥ 10 days under 2.5 mm in Jun–Sep.</p>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}

/** The growth chart's range widened to cover the forecast days, so the two charts share an axis. */
function domain(x: [string, string] | undefined, days: WeatherDay[]): [string, string] | undefined {
  if (!x || !days.length) return x;
  const lastDay = days[days.length - 1].date;
  return [x[0] < days[0].date ? x[0] : days[0].date, x[1] > lastDay ? x[1] : lastDay];
}

function soilLow(days: WeatherDay[]): boolean {
  const d = [...days].reverse().find((x) => x.soil_water != null);
  return d != null && d.soil_water! < 0.2;
}

function sum(xs: Array<number | null | undefined>): number {
  return xs.reduce<number>((a, b) => a + (b ?? 0), 0);
}

function lastSoil(days: WeatherDay[]): string {
  const d = [...days].reverse().find((x) => x.soil_water != null);
  return d ? `${Math.round(d.soil_water! * 100)}%` : '—';
}

function summary(days: WeatherDay[], events: EventRow[]): string[] {
  if (!days.length) return [];
  const out: string[] = [];
  const last30 = days.slice(-30);
  const rain30 = sum(last30.map((d) => d.rain_mm));
  const rainy30 = last30.filter((d) => (d.rain_mm ?? 0) >= 2.5).length;
  out.push(`Last 30 days: ${rain30.toFixed(0)} mm on ${rainy30} rainy day(s).`);
  let dry = 0;
  for (let i = days.length - 1; i >= 0 && (days[i].rain_mm ?? 0) < 2.5; i--) dry++;
  if (dry >= 1) out.push(`${dry} day(s) since the last rainy day.`);
  const tmax7 = days.slice(-7).map((d) => d.tmax).filter((v): v is number => v != null);
  if (tmax7.length) out.push(`Past week: max temperature ${Math.min(...tmax7).toFixed(0)}–${Math.max(...tmax7).toFixed(0)} °C.`);
  const soil = lastSoil(days);
  if (soil !== '—') out.push(`Root-zone soil water ${soil} of capacity.`);
  const fc = events.filter((e) => e.forecast);
  out.push(fc.length ? `${fc.length} weather alert(s) in the forecast.` : 'No weather alerts in the forecast.');
  return out;
}
