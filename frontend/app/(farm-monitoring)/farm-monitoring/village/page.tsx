'use client';

/**
 * Village view (C6 / WP6): one village's season context.
 *
 * Everything here is village-level and comes from the latest monitoring run's
 * VillageBaseline (GET /v1/villages/baseline): the village cropland against its
 * own past seasons, the monsoon onset, the cohort of monitored farms and the
 * risk windows that are open. It never scores a single farm; the farm list
 * links to each farm's own page.
 */

import { Suspense, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '../../../components/providers/AuthProvider';
import { KnowledgeBadge } from '../../../components/knowledge/KnowledgeBadge';
import { VillageConditionChip, VillageNormalChart } from '../../../components/village/VillageNormalChart';
import { DroughtPanel } from '../../../components/village/DroughtPanel';
import {
  Card, ClassChip, HealthPill, Kpi, Pill, SkeletonBlock, farmName, fmtDate, sentenceCase,
} from '../../_components/ui';
import { fmApi } from '../../_lib/api';
import { baselineQuery } from '../../_lib/village';
import type { ParcelView, VillageBaseline } from '../../_lib/types';

export default function VillagePage() {
  return (
    <Suspense fallback={<div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>}>
      <VillageView />
    </Suspense>
  );
}

function VillageView() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const place = useMemo(() => ({
    state: params.get('state'), district: params.get('district'),
    taluka: params.get('taluka'), village: params.get('village'),
  }), [params]);

  const [base, setBase] = useState<VillageBaseline | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  const [farms, setFarms] = useState<ParcelView[] | null>(null);

  useEffect(() => {
    if (!loading && !user) router.replace(`/login?callbackUrl=${encodeURIComponent(`/farm-monitoring/village?${params.toString()}`)}`);
  }, [loading, user, router, params]);

  // The place whose data is on screen; busy while it differs from the place asked for.
  const want = user && place.village ? baselineQuery(place) : '';
  const [loadedFor, setLoadedFor] = useState('');
  const busy = !!want && loadedFor !== want;
  useEffect(() => {
    if (!want || !place.village) return;
    let off = false;
    void Promise.all([
      fmApi<VillageBaseline>(`villages/baseline?${want}`)
        .then((b) => { if (!off) { setBase(b); setMissing(null); } })
        .catch((e: Error & { status?: number }) => {
          if (off) return;
          setBase(null);
          setMissing(e.status === 404 ? 'none' : e.message);
        }),
      fmApi<{ parcels: ParcelView[] }>(`parcels?summary=true&village=${encodeURIComponent(place.village)}`)
        .then((r) => { if (!off) setFarms(r.parcels.filter((p) =>
          (!place.district || (p.lgd?.district ?? '').toLowerCase() === place.district.toLowerCase()))); })
        .catch(() => { if (!off) setFarms([]); }),
    ]).finally(() => { if (!off) setLoadedFor(want); });
    return () => { off = true; };
  }, [want, place.village, place.district]);

  if (loading || !user) {
    return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>;
  }

  const where = [place.taluka, place.district, place.state].filter(Boolean).join(', ');
  const cohort = Object.entries(base?.cohort ?? {});
  const risk = base?.risk_summary as { fields_with_active?: number; active_by_agent?: Record<string, number>; note?: string } | undefined;
  const agents = Object.entries(risk?.active_by_agent ?? {});
  const onset = base?.onset ?? null;

  return (
    <div className="flex min-w-0 flex-col">
      <header className="flex flex-col gap-2 border-b border-rule bg-card px-4 py-4 sm:px-8">
        <nav aria-label="Breadcrumb" className="text-[13px] text-ink-muted">
          <Link href="/farm-monitoring" className="hover:text-accent hover:underline">Farm portfolio</Link>
          <span aria-hidden="true"> / </span>
          <span className="text-ink-2">Village {place.village ?? ''}</span>
        </nav>
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="font-display text-[26px] font-semibold tracking-tight text-ink">{place.village ?? 'Village'}</h1>
          {where && <span className="text-[14px] text-ink-2">{where}</span>}
          {base && <VillageConditionChip status={base.village_condition?.status} />}
          {base && <Pill tone="neutral">{sentenceCase(base.season)} {base.year}</Pill>}
          {base?.knowledge && <KnowledgeBadge knowledge={base.knowledge} />}
          {base && <span className="text-[13px] text-ink-muted">From the run of {fmtDate(base.as_of)}</span>}
        </div>
        <p className="text-[13px] text-ink-2">
          Village-level context for every farm here. It compares the village with its own past seasons; it never scores a single farm.
        </p>
      </header>

      <div className="flex flex-col gap-4 px-4 py-5 sm:px-8">
        {!place.village && (
          <p className="rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">No village given. Open a village from a farm’s page.</p>
        )}
        {busy && <Card><SkeletonBlock lines={5} /></Card>}

        {!busy && missing === 'none' && (
          <p className="rounded-lg border border-rule bg-card px-4 py-3 text-sm text-ink-2">
            No village baseline yet. It is built by the first monitoring run of a farm in this village: open a farm below and press <b>Start monitoring</b>.
          </p>
        )}
        {!busy && missing && missing !== 'none' && (
          <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">Could not load the village baseline: {missing}</p>
        )}

        {!busy && base && (
          <>
            <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
              <Kpi label={base.cohort_scope === 'yours' ? 'Your farms monitored' : 'Farms monitored'}
                   value={base.parcel_count == null ? '—' : String(base.parcel_count)}
                   hint={base.cohort_scope === 'withheld' ? 'cohort rebuilt on the next run' : 'in the latest run'} />
              {base.village_condition?.alignment === 'sowing_window' ? (
                <Kpi label="Season aligned on" value={base.village_condition.anchor ? fmtDate(base.village_condition.anchor, false) : '—'}
                     hint="rabi sowing-window start (crop packs)" />
              ) : (
                <Kpi label="Monsoon onset" value={onset?.date ? fmtDate(onset.date, false) : 'Not detected'}
                     hint={onset?.cumulative_mm != null ? `${Math.round(onset.cumulative_mm)} mm to onset` : undefined} />
              )}
              <Kpi label="False starts" value={String((onset?.false_starts ?? []).filter(Boolean).length)}
                   hint="rain followed by a dry spell" />
              <Kpi label="Farms in a risk window" value={String(risk?.fields_with_active ?? 0)}
                   hint={agents.length ? agents.map(([a, n]) => `${a} ${n}`).join(' · ') : 'none open'}
                   tone={(risk?.fields_with_active ?? 0) > 0 ? 'warn' : undefined} />
            </div>

            <Card title="Drought indicators" eyebrow="Village drought panel"
                  subtitle="Rainfall first, then what the crop and soil show. Each indicator is judged on its own.">
              <DroughtPanel drought={base.drought} />
            </Card>

            <Card title="This season against the village’s normal" eyebrow="Village cropland">
              <VillageNormalChart condition={base.village_condition} onsetDate={onset?.date ?? null} />
            </Card>

            {onset?.note && (
              <Card title="Monsoon onset" eyebrow="Weather">
                <p className="text-[13.5px] text-ink-2">{onset.note}</p>
                {!!(onset.false_starts ?? []).filter(Boolean).length && (
                  <p className="mt-1 text-[13px] text-ink-muted">
                    False starts: {(onset.false_starts ?? []).filter(Boolean).map((d) => fmtDate(d, false)).join(', ')}
                  </p>
                )}
                {base.knowledge?.onset_rule?.source && (
                  <p className="mt-1 text-[13px] text-ink-muted">Onset rule: {String(base.knowledge.onset_rule.source).replace(/_/g, ' ')}</p>
                )}
              </Card>
            )}

            <Card title="Monitored farms by crop" eyebrow="Cohort"
                  subtitle={base.cohort_scope === 'yours'
                    ? 'Your monitored farms here: sowing spread, stage and stress counts from the latest run. Farms of other clients are not included.'
                    : 'How the monitored farms here compare: sowing spread, stage and stress counts from the latest run.'}>
              {base.cohort_scope === 'withheld' ? <p className="text-[13px] text-ink-muted">{base.cohort_note ?? 'Cohort withheld.'}</p>
                : cohort.length === 0 ? <p className="text-[13px] text-ink-muted">No crops in the latest run.</p> : (
                <div className="overflow-x-auto">
                  <table className="w-full text-[13px]">
                    <thead className="text-left text-ink-2">
                      <tr className="border-b border-rule">
                        <th className="py-1.5 pr-3">Crop</th><th className="py-1.5 pr-3 text-right">Farms</th>
                        <th className="py-1.5 pr-3">Sowing (early · typical · late)</th><th className="py-1.5 pr-3">Stages</th>
                        <th className="py-1.5 pr-3">Latest health</th><th className="py-1.5">Knowledge</th>
                      </tr>
                    </thead>
                    <tbody>
                      {cohort.map(([crop, c]) => {
                        const k = base.knowledge?.crops?.[crop];
                        return (
                          <tr key={crop} className="border-b border-rule-soft align-top">
                            <td className="py-2 pr-3 font-medium text-ink">{sentenceCase(crop)}</td>
                            <td className="py-2 pr-3 text-right font-mono">{c.n}</td>
                            <td className="py-2 pr-3 text-ink-2">
                              {c.sowing?.p50
                                ? `${fmtDate(c.sowing.p10, false)} · ${fmtDate(c.sowing.p50, false)} · ${fmtDate(c.sowing.p90, false)}`
                                : 'No sowing estimate'}
                            </td>
                            <td className="py-2 pr-3 text-ink-2">
                              {Object.entries(c.stages ?? {}).map(([s, n]) => `${sentenceCase(s)} ${n}`).join(' · ') || '—'}
                            </td>
                            <td className="py-2 pr-3">
                              <span className="flex flex-wrap gap-x-3 gap-y-1">
                                {Object.entries(c.stress ?? {}).map(([s, n]) => (
                                  <span key={s} className="inline-flex items-center gap-1 text-ink-2">
                                    {s === 'not_scored' ? <span className="text-ink-muted">Not scored</span> : <ClassChip cls={s} />} {n}
                                  </span>
                                ))}
                              </span>
                            </td>
                            <td className="py-2 text-ink-2">{k?.readiness ?? '—'}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {risk?.note && <p className="mt-2 text-[12px] text-ink-muted">Risk windows: {risk.note}</p>}
            </Card>
          </>
        )}

        {!busy && place.village && (
          <Card title="Farms in this village" eyebrow="Your farms" subtitle="Each farm’s own stage and health; open one for its details.">
            {!farms?.length ? <p className="text-[13px] text-ink-muted">None of your registered farms are in this village.</p> : (
              <ul className="divide-y divide-rule">
                {farms.map((f) => (
                  <li key={f.parcel_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <Link href={`/farm-monitoring/${f.parcel_id}`} className="font-medium text-accent hover:underline">
                      {farmName(f)}{f.farmer_name ? ` · ${f.farmer_name}` : ''}
                    </Link>
                    <span className="flex flex-wrap items-center gap-2 text-[13px] text-ink-2">
                      {f.declared_crop && <span>{sentenceCase(f.declared_crop)}</span>}
                      {f.summary?.stage && <Pill tone="brand">{sentenceCase(f.summary.stage)}</Pill>}
                      <HealthPill health={f.summary?.health} villageContext={!!f.summary?.village_context} monitored={!!f.summary} />
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}
      </div>
    </div>
  );
}
