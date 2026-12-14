'use client';

/**
 * Crop-map circles: revenue circles (or any unit villages are tagged with)
 * that grow the same crop in one district, side by side, from the
 * classification and monitoring jobs. Data: GET /api/clusters.
 */

import { useEffect, useState } from 'react';
import Link from 'next/link';

interface Group {
  id: string;
  district: string;
  crop: string;
  sowing?: string | null;
  note?: string | null;
  rcIds: string[];
}

interface RcSummary {
  id: string;
  name: string;
  district: string;
  taluka?: string | null;
  crop: string;
  villages?: number | null;
  areaHa?: number | null;
  sowing?: string | null;
  classifiedVillages: number;
  running: number;
  failed: number;
  uploadedAreaHa: number;
  declaredCropAreaHa: number;
  othersAreaHa: number;
  declaredShare: number | null;
  meanConfidence: number | null;
  fieldCount: number;
  villageRuns: { name: string; job_id: string; area_ha: number }[];
  monitoredVillages: number;
  stress: Record<string, number>;
  sowingEarliest: string | null;
  sowingLatest: string | null;
  meanYieldTHa: number | null;
}

const pct = (v: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`);
const ha = (v: number) => v.toLocaleString('en-IN', { maximumFractionDigits: 1 });

function stressLine(counts: Record<string, number>): string {
  const entries = Object.entries(counts).filter(([, n]) => n > 0);
  if (!entries.length) return '—';
  const total = entries.reduce((s, [, n]) => s + n, 0);
  return entries.sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} ${Math.round((n / total) * 100)}%`).join(' · ');
}

function Column({ rc }: { rc: RcSummary }) {
  const rows: [string, string][] = [
    ['Villages classified', rc.villages == null ? String(rc.classifiedVillages) : `${rc.classifiedVillages} of ${rc.villages}`],
    ['Still running · failed', `${rc.running} · ${rc.failed}`],
    ['Declared area', rc.areaHa == null ? '—' : `${ha(rc.areaHa)} ha`],
    ['Area mapped', `${ha(rc.uploadedAreaHa)} ha`],
    [`Mapped as ${rc.crop}`, `${ha(rc.declaredCropAreaHa)} ha`],
    [`${rc.crop} share`, pct(rc.declaredShare)],
    ['Mapped as Others', `${ha(rc.othersAreaHa)} ha`],
    ['Fields', rc.fieldCount ? rc.fieldCount.toLocaleString('en-IN') : '—'],
    ['Mean confidence', rc.meanConfidence == null ? '—' : rc.meanConfidence.toFixed(2)],
    ['Villages monitored', String(rc.monitoredVillages)],
    ['Sowing window seen', rc.sowingEarliest ? `${rc.sowingEarliest} → ${rc.sowingLatest || rc.sowingEarliest}` : '—'],
    ['Stress', stressLine(rc.stress)],
    ['Mean yield (model)', rc.meanYieldTHa == null ? '—' : `${rc.meanYieldTHa.toFixed(2)} t/ha`],
  ];
  return (
    <section className="min-w-0 rounded-[14px] border border-rule bg-card p-5">
      <p className="label-mono">{[rc.district, rc.taluka].filter(Boolean).join(' · ')}</p>
      <h3 className="mt-1 font-display text-xl font-semibold text-ink">{rc.name}</h3>
      {rc.sowing && <p className="mt-1 text-xs text-ink-muted">Declared sowing: {rc.sowing}</p>}
      <dl className="mt-4 divide-y divide-rule-soft">
        {rows.map(([label, value]) => (
          <div key={label} className="flex items-baseline justify-between gap-3 py-2">
            <dt className="text-xs text-ink-muted">{label}</dt>
            <dd className="text-right text-sm font-medium text-ink tabular">{value}</dd>
          </div>
        ))}
      </dl>
      {rc.villageRuns.length > 0 && (
        <ul className="mt-3 space-y-1">
          {rc.villageRuns.map((v) => (
            <li key={v.job_id}>
              <Link href={`/classification?job=${encodeURIComponent(v.job_id)}`} className="text-xs text-accent hover:underline">
                {v.name}<span className="text-ink-muted"> · {ha(v.area_ha)} ha</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function CircleCompare() {
  const [groups, setGroups] = useState<Group[]>([]);
  const [groupId, setGroupId] = useState('');
  const [data, setData] = useState<{ group: Group; rcs: RcSummary[] } | null>(null);
  const [listDone, setListDone] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  // The comparison that last answered, and its error: busy until it is the chosen circle's.
  const [answered, setAnswered] = useState<{ key: string; error: string | null } | null>(null);
  const busy = !listDone || (!!groupId && answered?.key !== groupId);
  const error = listError ?? (answered?.key === groupId ? answered.error : null);

  useEffect(() => {
    let cancelled = false;
    fetch('/api/clusters', { credentials: 'include' })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error || 'Could not load the circles');
        if (cancelled) return;
        const list = (body.groups || []) as Group[];
        setGroups(list);
        setGroupId((cur) => cur || list[0]?.id || '');
        setListDone(true);
      })
      .catch((e) => {
        if (!cancelled) {
          setListError(e instanceof Error ? e.message : 'Could not load the circles');
          setListDone(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!groupId) return;
    let cancelled = false;
    fetch(`/api/clusters?group=${encodeURIComponent(groupId)}`, { credentials: 'include' })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error || 'Could not load the comparison');
        if (!cancelled) {
          setData(body);
          setAnswered({ key: groupId, error: null });
        }
      })
      .catch((e) => !cancelled && setAnswered({ key: groupId, error: e instanceof Error ? e.message : 'Could not load the comparison' }));
    return () => {
      cancelled = true;
    };
  }, [groupId]);

  const group = data?.group || groups.find((g) => g.id === groupId);
  const rcs = data?.rcs || [];
  const [left, right] = rcs;

  return (
    <div className="flex flex-col gap-4">
      <p className="text-[13px] text-ink-2">
        Circles that grow the same crop in one district, from the crop maps. Tag a village with its circle on the
        classification form and it appears here.
      </p>
      {groups.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {groups.map((g) => (
            <button key={g.id} type="button" onClick={() => setGroupId(g.id)} aria-pressed={groupId === g.id}
                    className={`h-8 rounded-full border px-3 text-xs ${groupId === g.id ? 'border-ink bg-ink text-white' : 'border-rule-strong bg-card text-ink-2 hover:border-ink-muted'}`}>
              {g.district} · {g.crop}
            </button>
          ))}
        </div>
      )}
      {!groups.length && !busy && !error && (
        <p className="rounded-[14px] border border-dashed border-rule-strong bg-card px-5 py-8 text-center text-sm text-ink-2">
          No circles yet. <Link href="/classification" className="text-accent hover:underline">Map a village&apos;s crops</Link> and tag it with its circle.
        </p>
      )}
      {group?.note && <p className="rounded-xl border border-rule bg-card px-4 py-3 text-sm text-ink-2">{group.note}</p>}
      {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}
      {busy && <p className="text-sm text-ink-muted">Loading circles…</p>}
      {!busy && rcs.length > 0 && (
        <div className={`grid gap-4 ${rcs.length >= 3 ? 'md:grid-cols-3' : rcs.length === 2 ? 'md:grid-cols-2' : ''}`}>
          {rcs.map((rc) => <Column key={rc.id} rc={rc} />)}
        </div>
      )}
      {!busy && rcs.length === 2 && left && right && (
        <section className="rounded-[14px] border border-rule bg-card px-5 py-4">
          <h3 className="text-sm font-semibold text-ink">Difference, {left.name} minus {right.name}</h3>
          <dl className="mt-2 grid gap-3 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-xs text-ink-muted">{group?.crop} share</dt>
              <dd className="font-medium tabular">
                {left.declaredShare == null || right.declaredShare == null ? '—' : `${Math.round((left.declaredShare - right.declaredShare) * 100)} points`}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-ink-muted">Mean confidence</dt>
              <dd className="font-medium tabular">
                {left.meanConfidence == null || right.meanConfidence == null ? '—' : (left.meanConfidence - right.meanConfidence).toFixed(2)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-ink-muted">Villages still to classify</dt>
              <dd className="font-medium tabular">
                {left.villages == null || right.villages == null ? '—' : `${left.villages - left.classifiedVillages} and ${right.villages - right.classifiedVillages}`}
              </dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  );
}
