'use client';

/**
 * Overview: what needs attention today, per product the account can use.
 *
 * Every number here is counted from stored records (credit farmers and
 * Farm Monitoring parcels) and filtered by the top-bar location scope.
 */

import { useEffect, useMemo, useState } from 'react';
import { countBySeason, seasonIdOf } from './lib/season';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from './components/providers/AuthProvider';
import { useScope } from './components/shell/ScopeProvider';
import { IconArrowRight } from './components/shell/icons';
import { hasModule, normalizeRole, type Role } from './lib/access';
import { farmerLocationParts, pipelineIdOf, type FarmerListItem } from './lib/farmerLocation';
import { farmerAssessHref } from './lib/farmerRoutes';
import { INDIA_STATES } from './lib/india_lgd_data';
import type { ParcelView } from './(farm-monitoring)/_lib/types';

const HEADLINE: Record<Role, string> = {
  super_admin: 'Platform overview',
  bank: 'Lending portfolio',
  agribusiness: 'Farms this season',
  esg: 'ESG & Carbon',
  cluster: 'Regional insights',
  farmer: 'My farms',
  pending: 'Access pending',
};

type Attention = { key: string; tone: 'warn' | 'info' | 'bad'; title: string; meta: string; module: string; href: string };

export default function OverviewPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const scope = useScope();
  const role = normalizeRole(user?.role);
  const canCredit = hasModule(role, 'credit');
  const canFarm = hasModule(role, 'farm');

  const [farmers, setFarmers] = useState<FarmerListItem[] | null>(null);
  const [parcels, setParcels] = useState<ParcelView[] | null>(null);
  const [farmError, setFarmError] = useState<string | null>(null);

  useEffect(() => {
    if (!loading && !user) router.replace('/login');
  }, [loading, user, router]);

  useEffect(() => {
    if (!user || !canCredit) return;
    let cancelled = false;
    fetch('/api/farms', { credentials: 'include' })
      .then((r) => r.json().then((d) => ({ ok: r.ok, d })))
      .then(({ ok, d }) => !cancelled && setFarmers(ok && Array.isArray(d.farmers) ? d.farmers : []))
      .catch(() => !cancelled && setFarmers([]));
    return () => {
      cancelled = true;
    };
  }, [user, canCredit]);

  useEffect(() => {
    if (!user || !canFarm) return;
    let cancelled = false;
    fetch('/api/farm-monitoring/parcels', { credentials: 'include' })
      .then((r) => r.json().then((d) => ({ ok: r.ok, d })))
      .then(({ ok, d }) => {
        if (cancelled) return;
        if (ok && Array.isArray(d.parcels)) setParcels(d.parcels);
        else {
          setParcels([]);
          setFarmError('Farm Monitoring service is not reachable.');
        }
      })
      .catch(() => {
        if (!cancelled) {
          setParcels([]);
          setFarmError('Farm Monitoring service is not reachable.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [user, canFarm]);

  const scopedFarmers = useMemo(
    () =>
      (farmers ?? []).filter((f) => {
        const p = farmerLocationParts(f);
        return scope.inScope(p.state, p.district);
      }),
    [farmers, scope]
  );
  const { inScope, inSeason } = scope;
  const locatedParcels = useMemo(
    () => (parcels ?? []).filter((p) => p.status !== 'retired' && inScope(p.lgd?.state, p.lgd?.district)),
    [parcels, inScope]
  );
  // Farms per crop season for the top bar's season picker, then the picked season's farms.
  const { setSeasonCounts } = scope;
  useEffect(() => {
    setSeasonCounts(parcels ? countBySeason(locatedParcels, seasonIdOf) : null);
    return () => setSeasonCounts(null);
  }, [parcels, locatedParcels, setSeasonCounts]);
  const scopedParcels = useMemo(
    () => locatedParcels.filter((p) => inSeason(seasonIdOf(p))),
    [locatedParcels, inSeason]
  );

  if (loading || !user) {
    return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading…</div>;
  }

  const assessed = scopedFarmers.filter((f) => f.has_assessment).length;
  const waiting = scopedFarmers.length - assessed;
  const active = scopedParcels.filter((p) => p.status === 'active').length;
  const pending = scopedParcels.filter((p) => p.status === 'pending_boundary');
  const rejected = scopedParcels.filter((p) => p.status === 'rejected');
  const farmArea = scopedParcels.reduce((s, p) => s + (typeof p.area_ha === 'number' ? p.area_ha : 0), 0);

  const attention: Attention[] = [];
  if (canCredit && waiting > 0) {
    const unassessed = scopedFarmers.filter((f) => !f.has_assessment);
    attention.push({
      key: 'waiting',
      tone: 'warn',
      title: `${waiting} farmer${waiting === 1 ? '' : 's'} waiting for a credit assessment`,
      meta: unassessed
        .slice(0, 3)
        .map((f) => f.farmer_name || 'Unnamed farmer')
        .join(', ') + (unassessed.length > 3 ? ` and ${unassessed.length - 3} more` : ''),
      module: 'Credit',
      href: '/farmer/farms',
    });
    const big = [...unassessed].sort((a, b) => (b.farms?.length ?? 0) - (a.farms?.length ?? 0))[0];
    if (big && (big.farms?.length ?? 0) >= 5) {
      attention.push({
        key: 'big-' + big._id,
        tone: 'warn',
        title: `${big.farmer_name || 'A farmer'} has ${big.farms?.length} plots and no assessment`,
        meta: 'Largest unassessed holding in scope',
        module: 'Credit',
        href: farmerAssessHref(pipelineIdOf(big)),
      });
    }
  }
  for (const p of pending.slice(0, 3)) {
    attention.push({
      key: 'pend-' + p.parcel_id,
      tone: 'info',
      title: `${p.farm_code || p.external_ref || p.parcel_id}: boundary to confirm`,
      meta: [p.declared_crop, p.lgd?.village, p.lgd?.district].filter(Boolean).join(' · ') || 'Registered from a pin',
      module: 'Farm',
      href: `/farm-monitoring/${encodeURIComponent(p.parcel_id)}`,
    });
  }
  for (const p of rejected.slice(0, 2)) {
    attention.push({
      key: 'rej-' + p.parcel_id,
      tone: 'bad',
      title: `${p.farm_code || p.external_ref || p.parcel_id}: not monitorable`,
      meta: 'Failed the viability or land-cover check',
      module: 'Farm',
      href: `/farm-monitoring/${encodeURIComponent(p.parcel_id)}`,
    });
  }

  const byState = stateTotals(scopedFarmers, scopedParcels);
  const maxCount = Math.max(1, ...byState.map((s) => s.farms + s.parcels));
  const today = new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'short', year: 'numeric' });
  const stillLoading = (canCredit && farmers === null) || (canFarm && parcels === null);
  const showWork = canCredit || canFarm;

  return (
    <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-6 px-4 py-6 sm:px-8 sm:py-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">
            {today} · {scope.label} · {scope.season.label}
          </span>
          <h1 className="font-display text-[30px] font-semibold tracking-tight text-ink">{HEADLINE[role]}</h1>
        </div>
        {canCredit ? (
          <PrimaryLink href="/farmer">New assessment</PrimaryLink>
        ) : canFarm ? (
          <PrimaryLink href="/farm-monitoring">Register farms</PrimaryLink>
        ) : null}
      </div>

      <section aria-label="Products" className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(260px,1fr))]">
        {canCredit && (
          <ProductCard title="Credit Assessment" note="Farmer and plot scores" href="/credit" cta="Open credit portfolio">
            <Stats
              loading={farmers === null}
              items={[
                { label: 'Farmers', value: scopedFarmers.length },
                { label: 'Assessed', value: assessed },
                { label: 'Waiting', value: waiting, tone: waiting > 0 ? 'warn' : undefined },
              ]}
            />
            <Bar parts={[{ value: assessed, className: 'bg-accent' }, { value: waiting, className: 'bg-[#F0B46A]' }]} />
          </ProductCard>
        )}
        {canFarm && (
          <ProductCard title="Farm Monitoring" note="5-day satellite sweep" href="/farm-monitoring" cta="Open farm monitoring">
            <Stats
              loading={parcels === null}
              items={[
                { label: 'Farms', value: scopedParcels.length, sub: farmArea > 0 ? `${farmArea.toFixed(1)} ha` : undefined },
                { label: 'Monitored', value: active },
                { label: 'To confirm', value: pending.length, tone: pending.length > 0 ? 'warn' : undefined },
              ]}
            />
            {farmError ? (
              <p className="text-[12px] text-bad">{farmError}</p>
            ) : (
              <Bar
                parts={[
                  { value: active, className: 'bg-[#2E8B57]' },
                  { value: pending.length, className: 'bg-[#F0B46A]' },
                  { value: rejected.length, className: 'bg-[#D9826E]' },
                ]}
              />
            )}
          </ProductCard>
        )}
        {hasModule(role, 'cluster') && (
          <ProductCard title="Cluster Analysis" note="Regional compare" href="/clusters" cta="Open cluster analysis">
            <p className="text-sm leading-relaxed text-ink-2">
              Compare districts, talukas and villages on crop area, sowing progress, crop health and rain. Every map
              carries its readiness level.
            </p>
          </ProductCard>
        )}
        {hasModule(role, 'esg') && (
          <ProductCard title="ESG & Carbon DMRV" note="Project monitoring" href="/esg" cta="Open ESG & Carbon">
            <p className="text-sm leading-relaxed text-ink-2">
              Project areas, carbon measurement, reporting and verification evidence.
            </p>
          </ProductCard>
        )}
      </section>

      {showWork && (
        <div className="flex flex-wrap items-start gap-4">
          <section className="min-w-0 flex-[2_1_460px] overflow-hidden rounded-[14px] border border-rule bg-card">
            <div className="flex items-center justify-between border-b border-rule-soft px-5 py-4">
              <h2 className="text-base font-semibold text-ink">Needs attention</h2>
              <span className="text-xs text-ink-muted">{scope.label}</span>
            </div>
            {stillLoading ? (
              <p className="px-5 py-6 text-sm text-ink-muted">Checking your farms…</p>
            ) : attention.length === 0 ? (
              <p className="px-5 py-6 text-sm text-ink-2">Nothing waiting. Every farmer in scope is assessed and every farm is monitored.</p>
            ) : (
              <ul>
                {attention.map((a) => (
                  <li key={a.key} className="border-b border-rule-soft last:border-b-0">
                    <Link href={a.href} className="flex items-center gap-3.5 px-5 py-3.5 hover:bg-paper-raised">
                      <span
                        aria-hidden="true"
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          a.tone === 'warn' ? 'bg-[#D9761E]' : a.tone === 'bad' ? 'bg-[#C2410C]' : 'bg-[#2F6FDE]'
                        }`}
                      />
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="truncate text-sm font-medium text-ink">{a.title}</span>
                        <span className="truncate text-xs text-ink-muted">{a.meta}</span>
                      </span>
                      <span className="label-mono shrink-0 text-[10px]">{a.module}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="flex min-w-0 flex-[1_1_300px] flex-col gap-3.5 rounded-[14px] border border-rule bg-card px-5 py-4">
            <div className="flex items-baseline justify-between">
              <h2 className="text-base font-semibold text-ink">By state</h2>
              <span className="text-xs text-ink-muted">tap to set scope</span>
            </div>
            {stillLoading ? (
              <p className="text-sm text-ink-muted">Loading…</p>
            ) : byState.length === 0 ? (
              <p className="text-sm text-ink-2">No farmers or farms in this scope yet.</p>
            ) : (
              byState.map((s) => (
                <button
                  key={s.name}
                  type="button"
                  disabled={!s.code}
                  onClick={() => s.code && scope.setState({ code: s.code, name: s.name })}
                  className="flex flex-col gap-1.5 rounded-md text-left disabled:cursor-default"
                >
                  <span className="flex w-full justify-between gap-2 text-[13px] text-ink">
                    <span className="truncate">{s.name}</span>
                    <span className="tabular shrink-0 text-ink-2">
                      {[canCredit && `${s.farmers} farmers`, canFarm && `${s.parcels} monitored`].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                  <span className="block h-1.5 w-full rounded-full bg-rule-soft">
                    <span
                      className="block h-1.5 rounded-full bg-accent"
                      style={{ width: `${Math.max(3, Math.round(((s.farms + s.parcels) / maxCount) * 100))}%` }}
                    />
                  </span>
                </button>
              ))
            )}
          </section>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ parts */

function PrimaryLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link
      href={href}
      className="inline-flex h-[42px] items-center rounded-lg bg-brand px-[18px] text-sm font-semibold text-brand-ink hover:bg-brand-hover"
    >
      {children}
    </Link>
  );
}

function ProductCard({
  title,
  note,
  href,
  cta,
  children,
}: {
  title: string;
  note: string;
  href: string;
  cta: string;
  children: React.ReactNode;
}) {
  return (
    <article className="flex flex-col gap-4 rounded-[14px] border border-rule bg-card p-5">
      <div className="flex items-center justify-between gap-2">
        <span className="label-mono">{title}</span>
        <span className="text-[11px] text-ink-muted">{note}</span>
      </div>
      {children}
      <Link href={href} className="mt-auto inline-flex items-center gap-1.5 text-sm font-medium text-accent hover:underline">
        {cta}
        <IconArrowRight size={14} />
      </Link>
    </article>
  );
}

function Stats({
  loading,
  items,
}: {
  loading: boolean;
  items: { label: string; value: number; sub?: string; tone?: 'warn' }[];
}) {
  return (
    <div className="grid grid-cols-3 gap-2">
      {items.map((it) => (
        <div key={it.label} className="flex flex-col gap-0.5">
          <span
            className={`font-display tabular text-[28px] font-semibold leading-tight ${
              loading ? 'text-rule-strong' : it.tone === 'warn' ? 'text-accent-gold' : 'text-ink'
            }`}
          >
            {loading ? '–' : it.value}
          </span>
          <span className="text-xs text-ink-muted">
            {it.label}
            {it.sub && !loading ? ` · ${it.sub}` : ''}
          </span>
        </div>
      ))}
    </div>
  );
}

function Bar({ parts }: { parts: { value: number; className: string }[] }) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  return (
    <div className="flex h-2 overflow-hidden rounded-full bg-rule-soft" aria-hidden="true">
      {total > 0 && parts.map((p, i) => <span key={i} className={p.className} style={{ width: `${(p.value / total) * 100}%` }} />)}
    </div>
  );
}

type StateRow = { name: string; code: string | null; farmers: number; farms: number; parcels: number };

function stateTotals(farmers: FarmerListItem[], parcels: ParcelView[]): StateRow[] {
  const rows = new Map<string, StateRow>();
  const row = (name: string) => {
    const key = name.toLowerCase();
    let r = rows.get(key);
    if (!r) {
      const hit = INDIA_STATES.find((s) => s.name.toLowerCase() === key);
      r = { name: hit?.name ?? name, code: hit?.lgd_code ?? null, farmers: 0, farms: 0, parcels: 0 };
      rows.set(key, r);
    }
    return r;
  };
  for (const f of farmers) {
    const r = row(farmerLocationParts(f).state || 'Unknown location');
    r.farmers += 1;
    r.farms += f.farms?.length ?? 0;
  }
  for (const p of parcels) row(p.lgd?.state || 'Unknown location').parcels += 1;
  return [...rows.values()].sort((a, b) => b.farms + b.parcels - (a.farms + a.parcels)).slice(0, 8);
}
