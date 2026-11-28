'use client';

import { useMemo, useState } from 'react';
import type { Frame, ParcelAlert, StressLook } from '../_lib/types';
import {
  Card, ClassChip, SeverityChip, SkeletonBlock, Tabs, daysBetween, fmtDate, nutrientStatus, titleCase, todayIso,
} from './ui';

type Tab = 'health' | 'nutrient' | 'pest';
const PEST_TYPES = ['pest_risk_window', 'disease_risk_window'];

/** Crop condition per satellite timestamp: health, nutrient, pest & disease, side by side as tabs.
 *  Clicking a date shows that date on the map. */
export function ConditionPanel({
  looks, frames, alerts, loading, selectedDate, onPickDate, sowing,
}: {
  sowing?: string | null;
  looks: StressLook[];
  frames: Frame[];
  alerts: ParcelAlert[];
  loading: boolean;
  selectedDate: string | null;
  onPickDate: (date: string, product?: string) => void;
}) {
  const [tab, setTab] = useState<Tab>('health');
  const mean = useMemo(() => {
    const m: Record<string, Record<string, number | undefined>> = {};
    for (const f of frames) (m[f.product] ||= {})[f.observed_on] = f.stats?.mean;
    return m;
  }, [frames]);
  const rows = useMemo(() => [...looks].filter((l) => l.class && l.class !== 'pre_sowing').reverse(), [looks]);
  const pests = alerts.filter((a) => PEST_TYPES.includes(a.type));
  const nutrientFlags = looks.filter((l) => l.type === 'Nutrient deficiency').length;

  return (
    <Card title="Crop health status" subtitle="Each clear satellite pass this season, compared with the crop's expected growth. Pick a row to show that date on the map." className="flex h-full min-h-0 flex-col">
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { key: 'health', label: 'Crop health', count: rows.length },
          { key: 'nutrient', label: 'Nutrient', count: nutrientFlags || undefined },
          { key: 'pest', label: 'Pest & disease', count: pests.length },
        ]}
      />
      <div className="min-h-0 flex-1 overflow-y-auto max-xl:max-h-[480px]">
        {loading ? <SkeletonBlock lines={8} /> : tab === 'health' ? (
          <HealthTable rows={rows} ndvi={mean.ndvi ?? {}} selected={selectedDate} onPick={(d) => onPickDate(d, 'ndvi')} sowing={sowing} />
        ) : tab === 'nutrient' ? (
          <NutrientTable rows={rows} ndre={mean.ndre ?? {}} selected={selectedDate} onPick={(d) => onPickDate(d, 'ndre')} />
        ) : (
          <PestList alerts={pests} />
        )}
      </div>
    </Card>
  );
}

function HealthTable({ rows, ndvi, selected, onPick, sowing }: {
  rows: StressLook[]; ndvi: Record<string, number | undefined>; selected: string | null; onPick: (d: string) => void;
  sowing?: string | null;
}) {
  if (!rows.length) return <p className="text-[13px] text-ink-muted">No satellite passes scored yet.</p>;
  const uncompared = rows.filter((r) => r.class === 'not_compared').length;
  return (
    <>
      {uncompared > 0 && (
        <p className="text-[12.5px] text-warn bg-warn-bg rounded px-2 py-1 mb-2">
          {uncompared} pass(es) could not be compared: no other monitored farms of this crop nearby and no reference
          growth curve for it yet.
        </p>
      )}
      <table className="w-full text-[14px]">
        <thead className="label-mono sticky top-0 bg-card text-[11px]">
          <tr>
            <th className="text-left font-medium py-1">Date</th>
            <th className="text-right font-medium pr-2">DAS</th>
            <th className="text-right font-medium pr-2">NDVI</th>
            <th className="text-left font-medium">Condition</th>
            <th className="text-left font-medium">Likely cause</th>
            <th className="text-right font-medium">Affected</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule-soft">
          {rows.map((l) => (
            <tr key={l.date} onClick={() => onPick(l.date)}
                className={`cursor-pointer hover:bg-paper-raised ${selected === l.date ? 'bg-[#EDF7D6]' : ''}`}>
              <td className="py-2 whitespace-nowrap">{fmtDate(l.date, false)}</td>
              <td className="text-right pr-2 font-mono tabular">{sowing ? daysBetween(sowing, l.date) : l.das ?? '—'}</td>
              <td className="text-right pr-2 font-mono tabular">{ndvi[l.date] != null ? ndvi[l.date]!.toFixed(2) : '—'}</td>
              <td><ClassChip cls={l.class} />{l.confirmed ? <span className="ml-1 text-ink-muted">·persisting</span> : null}</td>
              <td>{l.type || '—'}</td>
              <td className="text-right font-mono tabular">{l.stressed_fraction != null ? `${Math.round(l.stressed_fraction * 100)}%` : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-[12px] text-ink-muted mt-2">Satellites show stress, not its exact cause. Check the field before acting.</p>
    </>
  );
}

function NutrientTable({ rows, ndre, selected, onPick }: {
  rows: StressLook[]; ndre: Record<string, number | undefined>; selected: string | null; onPick: (d: string) => void;
}) {
  const scored = rows.filter((l) => l.z?.ndre != null && l.class !== 'establishing');
  const latest = nutrientStatus(scored[0]?.z?.ndre);
  if (!rows.length) return <p className="text-[13px] text-ink-muted">No satellite passes scored yet.</p>;
  return (
    <>
      {latest ? (
        <div className="flex items-start gap-2 mb-2 rounded-lg border border-rule px-2 py-1.5">
          <span className="mt-1 inline-block w-2.5 h-2.5 rounded-full shrink-0" style={{ background: latest.color }} aria-hidden />
          <p className="text-[13px] text-ink-2"><b>{latest.label}.</b> {latest.text} (latest {fmtDate(scored[0].date, false)})</p>
        </div>
      ) : (
        <p className="text-[12.5px] text-ink-muted mb-2">No red-edge comparison yet: this needs other monitored farms of the same crop nearby. NDRE values are shown as measured, coloured by the template below.</p>
      )}
      <table className="w-full text-[14px]">
        <thead className="label-mono sticky top-0 bg-card text-[11px]">
          <tr>
            <th className="text-left font-medium py-1">Date</th>
            <th className="text-right font-medium pr-2">NDRE</th>
            <th className="text-right font-medium pr-2">vs expected (z)</th>
            <th className="text-left font-medium">Nitrogen status</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule-soft">
          {rows.map((l) => {
            const s = l.class === 'establishing' ? null : nutrientStatus(l.z?.ndre);
            const flagged = l.type === 'Nutrient deficiency';
            return (
              <tr key={l.date} onClick={() => onPick(l.date)}
                  className={`cursor-pointer hover:bg-paper-raised ${selected === l.date ? 'bg-[#EDF7D6]' : ''}`}>
                <td className="py-2 whitespace-nowrap">{fmtDate(l.date, false)}</td>
                <td className="text-right pr-2 font-mono tabular">{ndre[l.date] != null ? ndre[l.date]!.toFixed(2) : '—'}</td>
                <td className="text-right pr-2 font-mono tabular">{l.z?.ndre != null ? l.z.ndre.toFixed(1) : '—'}</td>
                <td>
                  {s ? (
                    <span className="inline-flex items-center gap-1">
                      <span className="inline-block w-2 h-2 rounded-full" style={{ background: s.color }} aria-hidden />{s.label}
                    </span>
                  ) : l.class === 'establishing' ? 'Establishing' : '—'}
                  {flagged ? <span className="ml-1 font-semibold text-warn">· deficiency flagged</span> : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="text-[12px] text-ink-muted mt-2">Canopy nitrogen from the red-edge band: not a soil test and not a fertiliser rate.</p>
    </>
  );
}

function PestList({ alerts }: { alerts: ParcelAlert[] }) {
  const t = todayIso();
  const groups: Array<[string, ParcelAlert[]]> = [
    ['Active now', alerts.filter((a) => a.starts <= t && a.expires >= t)],
    ['Coming up', alerts.filter((a) => a.starts > t)],
    ['Earlier this season', alerts.filter((a) => a.expires < t).reverse()],
  ];
  if (!alerts.length) {
    return <p className="text-[13px] text-ink-muted">No pest or disease risk windows this season.</p>;
  }
  return (
    <div className="space-y-3">
      <p className="text-[12.5px] text-ink-muted">Weather and crop stage favour these pests and diseases. They are risk windows, not detections.</p>
      {groups.map(([label, list]) => (
        <div key={label}>
          <h4 className="text-[10px] font-semibold uppercase tracking-wide text-ink-muted mb-1">{label} ({list.length})</h4>
          {!list.length ? <p className="text-[12.5px] text-ink-muted">None</p> : (
            <ul className="space-y-1.5">
              {list.map((a) => (
                <li key={a.alert_id} className="rounded-lg border border-rule px-2.5 py-2 text-[13px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink">{a.agent || titleCase(a.type)}</span>
                    <SeverityChip severity={a.severity} />
                  </div>
                  <p className="text-ink-muted">
                    {a.type === 'disease_risk_window' ? 'Disease' : 'Pest'} · {fmtDate(a.starts, false)} → {fmtDate(a.expires, false)}
                    {a.stage ? ` · ${titleCase(a.stage)}` : ''}{a.evidence?.forecast ? ' · from forecast' : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}
