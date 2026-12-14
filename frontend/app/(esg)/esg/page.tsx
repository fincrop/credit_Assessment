'use client';

/**
 * ESG & Carbon DMRV › Projects.
 *
 * A project is a set of registered farms checked against one or more frameworks (EUDR
 * now; the carbon methodologies and other ESG frameworks plug into the same project).
 * Every check becomes evidence with its sources and limits; the platform prepares
 * evidence for review, it never certifies.
 */

import { Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '../../components/providers/AuthProvider';
import { useScope } from '../../components/shell/ScopeProvider';
import { PlotPicker } from '../_components/PlotPicker';
import { ProjectBoundaryEditor } from '../_components/ProjectBoundaryEditor';
import { RISK_STYLE, esgApi, type BoundarySource, type EsgProjectSummary, type FrameworkInfo, type ProjectBoundary, type Risk } from '../_lib/esg';

const BTN_PRIMARY = 'inline-flex h-10 items-center justify-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50';
const BTN_SECONDARY = 'inline-flex h-10 items-center justify-center rounded-lg border border-rule-strong bg-card px-4 text-sm text-ink hover:border-ink-muted';
const INPUT = 'h-10 rounded-lg border border-rule-strong bg-card px-3 text-[14px] text-ink outline-none focus:border-accent';

function fmtDay(d?: string | null) {
  if (!d) return '—';
  const t = new Date(d);
  return Number.isNaN(t.getTime()) ? '—' : t.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

export default function EsgProjectsPage() {
  const { user } = useAuth();
  const scope = useScope();
  const [projects, setProjects] = useState<EsgProjectSummary[] | null>(null);
  const [frameworks, setFrameworks] = useState<FrameworkInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, f] = await Promise.all([
        esgApi<{ projects: EsgProjectSummary[] }>('projects'),
        esgApi<{ frameworks: FrameworkInfo[] }>('frameworks'),
      ]);
      setProjects(p.projects);
      setFrameworks(f.frameworks);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load projects');
      setProjects((c) => c ?? []);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads from the API when the page opens: syncing with the server is what this effect is for
    if (user) void load();
  }, [user, load]);

  const fwName = useMemo(() => new Map(frameworks.map((f) => [f.framework, f.short || f.name])), [frameworks]);
  const active = (projects ?? []).filter((p) => p.status === 'active');
  const plots = active.reduce((n, p) => n + p.plots, 0);
  const risk = (k: Risk) => active.reduce((n, p) => n + (p.plots_by_risk[k] ?? 0), 0);
  const checked = risk('low') + risk('review') + risk('high') + risk('unknown');

  return (
    <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-5 px-4 py-6 sm:px-8">
      <Suspense fallback={null}><OpenNewFromUrl onOpen={() => setCreating(true)} /></Suspense>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">ESG & Carbon DMRV · {scope.label}</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">{creating ? 'New project' : 'Projects'}</h1>
          <p className="max-w-3xl text-[14px] text-ink-2">
            Check your registered farms against a framework. Each check becomes evidence with its sources and limits,
            ready for your team and an independent reviewer. Zucarto prepares evidence; it never certifies or issues credits.
          </p>
        </div>
        {creating
          ? <button type="button" className={BTN_SECONDARY} onClick={() => setCreating(false)}>← Back to projects</button>
          : <button type="button" className={BTN_PRIMARY} onClick={() => setCreating(true)}>New project</button>}
      </div>

      {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}

      {creating ? (
        <NewProject frameworks={frameworks} onCancel={() => setCreating(false)} />
      ) : (
        <>
          <section aria-label="Summary" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(160px,1fr))]">
            <Stat label="Projects" value={projects ? String(active.length) : '–'} hint={`${(projects ?? []).length - active.length} archived`} />
            <Stat label="Plots" value={projects ? String(plots) : '–'} hint={`${checked} checked`} />
            <Stat label="High risk" value={projects ? String(risk('high')) : '–'} color={risk('high') ? RISK_STYLE.high.color : undefined} hint="need a field check" />
            <Stat label="Needs review" value={projects ? String(risk('review')) : '–'} hint="specialist or team look" />
            <Stat label="Low risk" value={projects ? String(risk('low')) : '–'} color={risk('low') ? RISK_STYLE.low.color : undefined} hint="evidence ready to review" />
          </section>

          <section aria-label="Frameworks" className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {frameworks.map((f) => (
              <div key={f.framework} className="flex flex-col gap-1.5 rounded-[14px] border border-rule bg-card p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[15px] font-semibold text-ink">{f.name}</span>
                  <span className="rounded-full bg-rule-soft px-2 py-0.5 font-mono text-[11px] text-ink-2">{f.short}</span>
                </div>
                <p className="text-[13px] text-ink-2">
                  {f.requirements} requirements · automatic checks: {f.checks.length}
                  {f.cutoff_date ? ` · cut-off ${fmtDay(f.cutoff_date)}` : ''}
                </p>
                {f.note && <p className="text-[12.5px] text-ink-muted">{f.note}</p>}
              </div>
            ))}
          </section>

          <section aria-label="Projects" className="rounded-[14px] border border-rule bg-card">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] border-collapse text-[14px]">
                <thead>
                  <tr className="label-mono text-left text-[11px]">
                    <th className="border-b border-rule px-4 py-2.5 font-medium">Project</th>
                    <th className="border-b border-rule px-3 py-2.5 font-medium">Frameworks</th>
                    <th className="border-b border-rule px-3 py-2.5 font-medium">Plots</th>
                    <th className="w-[28%] border-b border-rule px-3 py-2.5 font-medium">Plot risk</th>
                    <th className="border-b border-rule px-3 py-2.5 font-medium">Last evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {projects === null ? (
                    <tr><td colSpan={5} className="px-4 py-8 text-center text-ink-muted">Loading projects…</td></tr>
                  ) : (projects ?? []).length === 0 ? (
                    <tr><td colSpan={5} className="px-4 py-10 text-center text-ink-2">
                      No projects yet. <button type="button" className="text-accent hover:underline" onClick={() => setCreating(true)}>Create one</button> from
                      your registered farms.
                    </td></tr>
                  ) : (projects ?? []).map((p) => <ProjectRow key={p.project_id} p={p} fwName={fwName} />)}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function OpenNewFromUrl({ onOpen }: { onOpen: () => void }) {
  const params = useSearchParams();
  const want = params.get('new');
  useEffect(() => {
    if (want) onOpen();
  }, [want, onOpen]);
  return null;
}

function Stat({ label, value, hint, color }: { label: string; value: string; hint?: string; color?: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-rule bg-card px-4 py-3.5">
      <span className="label-mono">{label}</span>
      <span className="font-display tabular text-[26px] font-semibold leading-tight text-ink" style={color ? { color } : undefined}>{value}</span>
      {hint && <span className="text-xs text-ink-muted">{hint}</span>}
    </div>
  );
}

function ProjectRow({ p, fwName }: { p: EsgProjectSummary; fwName: Map<string, string | undefined> }) {
  const router = useRouter();
  const parts: Array<[Risk | 'none', number]> = [
    ['high', p.plots_by_risk.high ?? 0], ['review', p.plots_by_risk.review ?? 0],
    ['unknown', p.plots_by_risk.unknown ?? 0], ['low', p.plots_by_risk.low ?? 0],
  ];
  const checked = parts.reduce((n, [, v]) => n + v, 0);
  parts.push(['none', Math.max(0, p.plots - checked)]);
  return (
    <tr onClick={() => router.push(`/esg/${p.project_id}`)} className={`cursor-pointer border-b border-rule-soft hover:bg-paper-raised ${p.status === 'archived' ? 'opacity-60' : ''}`}>
      <td className="px-4 py-3">
        <Link href={`/esg/${p.project_id}`} className="font-semibold text-ink hover:underline">{p.name}</Link>
        <div className="mt-0.5 text-[12.5px] text-ink-muted">
          {[p.commodity, p.period_start || p.period_end ? `${fmtDay(p.period_start)} – ${fmtDay(p.period_end)}` : null, p.status === 'archived' ? 'archived' : null]
            .filter(Boolean).join(' · ') || '—'}
        </div>
      </td>
      <td className="px-3 py-3">
        <div className="flex flex-wrap gap-1">
          {p.frameworks.map((f) => <span key={f} className="rounded-full bg-info-bg px-2 py-0.5 text-[12px] font-semibold text-info">{fwName.get(f) ?? f}</span>)}
        </div>
      </td>
      <td className="px-3 py-3 tabular text-ink-2">{p.plots}</td>
      <td className="px-3 py-3">
        {p.plots ? (
          <div className="flex h-3.5 w-full overflow-hidden rounded-full bg-rule-soft" role="img"
               aria-label={parts.map(([k, n]) => `${RISK_STYLE[k].label} ${n}`).join(', ')}>
            {parts.filter(([, n]) => n > 0).map(([k, n]) => (
              <span key={k} title={`${RISK_STYLE[k].label}: ${n}`} className="h-full border-r border-card last:border-r-0"
                    style={{ width: `${(n / p.plots) * 100}%`, background: RISK_STYLE[k].color, opacity: k === 'none' ? 0.45 : 1 }} />
            ))}
          </div>
        ) : <span className="text-ink-muted">No plots</span>}
        <div className="mt-1 text-[12px] text-ink-muted">
          {checked ? `${p.plots_by_risk.high ?? 0} high · ${p.plots_by_risk.review ?? 0} review · ${p.plots_by_risk.low ?? 0} low` : 'Checks not run yet'}
        </div>
      </td>
      <td className="px-3 py-3 text-ink-2">{fmtDay(p.last_evidence_at)}<div className="text-[12px] text-ink-muted">{p.evidence_items} items</div></td>
    </tr>
  );
}

function NewProject({ frameworks, onCancel }: { frameworks: FrameworkInfo[]; onCancel: () => void }) {
  const router = useRouter();
  const [name, setName] = useState('');
  const [chosen, setChosen] = useState<string[]>(['eudr']);
  const [commodity, setCommodity] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [notes, setNotes] = useState('');
  const [plots, setPlots] = useState<string[]>([]);
  const [boundary, setBoundary] = useState<ProjectBoundary | null>(null);
  const [boundarySource, setBoundarySource] = useState<BoundarySource | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const commodities = [...new Set(frameworks.filter((f) => chosen.includes(f.framework)).flatMap((f) => f.commodities))];

  const submit = async () => {
    setError(null);
    if (name.trim().length < 2) return setError('Give the project a name.');
    if (!chosen.length) return setError('Choose at least one framework.');
    if (!plots.length) return setError('Choose the farms this project covers.');
    setBusy(true);
    try {
      const p = await esgApi<EsgProjectSummary>('projects', {
        method: 'POST',
        body: JSON.stringify({ name: name.trim(), frameworks: chosen, parcel_ids: plots, commodity: commodity || null,
                               period_start: start || null, period_end: end || null, notes: notes || null,
                               boundary, boundary_source: boundary ? boundarySource : null }),
      });
      router.push(`/esg/${p.project_id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not create the project');
      setBusy(false);
    }
  };

  return (
    <section className="grid gap-5 rounded-[14px] border border-rule bg-card p-5 lg:grid-cols-[1fr_1.2fr]">
      <div className="flex flex-col gap-4">
        <Field label="Project name"><input className={INPUT} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Kodagu coffee suppliers 2026" /></Field>
        <div className="flex flex-col gap-1.5">
          <span className="text-[13px] font-medium text-ink-2">Frameworks</span>
          {frameworks.map((f) => (
            <label key={f.framework} className="flex items-start gap-2.5 rounded-[10px] border border-rule px-3 py-2.5">
              <input type="checkbox" className="mt-1 h-4 w-4 accent-[#1D6B45]" checked={chosen.includes(f.framework)}
                     onChange={() => setChosen((c) => (c.includes(f.framework) ? c.filter((x) => x !== f.framework) : [...c, f.framework]))} />
              <span>
                <span className="block text-[14px] font-semibold text-ink">{f.name}</span>
                <span className="block text-[12.5px] text-ink-2">{f.requirements} requirements · {f.version}</span>
              </span>
            </label>
          ))}
        </div>
        <Field label="Commodity">
          <select className={INPUT} value={commodity} onChange={(e) => setCommodity(e.target.value)}>
            <option value="">Not specified</option>
            {commodities.map((c) => <option key={c} value={c}>{c[0].toUpperCase() + c.slice(1)}</option>)}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Period from"><input type="date" className={INPUT} value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="Period to"><input type="date" className={INPUT} value={end} min={start || undefined} onChange={(e) => setEnd(e.target.value)} /></Field>
        </div>
        <Field label="Notes (optional)">
          <textarea className={`${INPUT} h-20 py-2`} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Buyer, lot, contract or programme reference" />
        </Field>
      </div>
      <div className="flex flex-col gap-3">
        <span className="text-[13px] font-medium text-ink-2">Farms in this project</span>
        <PlotPicker value={plots} onChange={setPlots} />
        <div className="flex flex-col gap-1.5 border-t border-rule-soft pt-3">
          <span className="text-[13px] font-medium text-ink-2">Project area (boundary)</span>
          <ProjectBoundaryEditor farmIds={plots} boundary={boundary} source={boundarySource}
                                 onChange={(b, src) => { setBoundary(b); setBoundarySource(src); }} />
        </div>
        {error && <p className="text-sm text-bad">{error}</p>}
        <div className="flex gap-2">
          <button type="button" className={BTN_PRIMARY} disabled={busy} onClick={() => void submit()}>{busy ? 'Creating…' : 'Create project'}</button>
          <button type="button" className={BTN_SECONDARY} onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </section>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-[13px] font-medium text-ink-2">{label}</span>
      {children}
    </label>
  );
}
