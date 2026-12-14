'use client';

/**
 * ESG & Carbon DMRV › Project.
 *
 * One project, one or more frameworks. For each framework: run its automatic checks,
 * see every plot's result on a map and in a table, work through the requirement
 * checklist (what satellite data can show, what needs a document or a field visit),
 * record evidence, review it, and download the evidence pack. Nothing here certifies.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useAuth } from '../../../components/providers/AuthProvider';
import { AoiMap } from '../../../(classification-monitoring)/classification/components/AoiMap';
import { PlotPicker } from '../../_components/PlotPicker';
import { ProjectBoundaryEditor, toAreas } from '../../_components/ProjectBoundaryEditor';
import { Vm0051Calculator } from '../../_components/Vm0051Calculator';
import { BoundaryStatusChip } from '../../../components/boundary/BoundaryReview';
import {
  CHECK_LABELS, EVIDENCE_STATUS_LABELS, RISK_STYLE, STATE_LABELS, VERDICT_LABELS, esgApi,
  type BoundarySource, type CheckRun, type EvidenceItem, type PlotRow, type ProjectBoundary, type ProjectDetail,
  type RequirementRow, type Risk,
} from '../../_lib/esg';

const BTN_PRIMARY = 'inline-flex h-10 items-center justify-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50';
const BTN_SECONDARY = 'inline-flex h-10 items-center justify-center rounded-lg border border-rule-strong bg-card px-4 text-sm text-ink hover:border-ink-muted disabled:opacity-50';
const INPUT = 'h-9 rounded-lg border border-rule-strong bg-card px-2.5 text-[13px] text-ink outline-none focus:border-accent';
const TONE: Record<string, string> = {
  ok: 'bg-ok-bg text-ok', warn: 'bg-warn-bg text-warn', bad: 'bg-bad-bg text-bad', info: 'bg-info-bg text-info', neutral: 'bg-rule-soft text-ink-2',
};
const RS_LABEL: Record<string, { label: string; cls: string }> = {
  yes: { label: 'Satellite: yes', cls: 'bg-ok-bg text-ok' },
  partly: { label: 'Satellite: partly', cls: 'bg-warn-bg text-warn' },
  no: { label: 'Documents / field', cls: 'bg-rule-soft text-ink-2' },
};
const REVIEW_CHOICES = ['available_unreviewed', 'quality_checked', 'requires_field', 'requires_specialist', 'insufficient',
  'accepted_by_team', 'submitted', 'external_accepted', 'external_rejected'];

function fmtDay(d?: string | null) {
  if (!d) return '—';
  const t = new Date(d);
  return Number.isNaN(t.getTime()) ? '—' : t.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

export default function EsgProjectPage() {
  const { user } = useAuth();
  const { projectId } = useParams<{ projectId: string }>();
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [framework, setFramework] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [run, setRun] = useState<CheckRun | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [editPlots, setEditPlots] = useState<string[] | null>(null);
  const [editArea, setEditArea] = useState(false);
  const [areaBusy, setAreaBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const p = await esgApi<ProjectDetail>(`projects/${projectId}`);
      setProject(p);
      setFramework((f) => f ?? p.frameworks[0] ?? null);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load the project');
    }
  }, [projectId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads from the API when the page opens: syncing with the server is what this effect is for
    if (user) void load();
  }, [user, load]);

  // Follow a running check until it finishes, then reload.
  useEffect(() => {
    if (!run || run.status === 'done' || run.status === 'failed') return;
    const t = setInterval(async () => {
      try {
        const r = await esgApi<CheckRun>(`runs/${run.run_id}`);
        setRun(r);
        if (r.status === 'done' || r.status === 'failed') void load();
      } catch { /* keep the last status */ }
    }, 3000);
    return () => clearInterval(t);
  }, [run, load]);

  const startChecks = async () => {
    if (!framework) return;
    setNotice(null);
    try {
      const r = await esgApi<{ run_id: string; plots: number }>(`projects/${projectId}/checks`, {
        method: 'POST', body: JSON.stringify({ framework }),
      });
      setRun({ run_id: r.run_id, status: 'queued', message: `Queued for ${r.plots} plot(s)` });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not start the checks');
    }
  };

  const savePlots = async () => {
    if (!editPlots) return;
    try {
      await esgApi(`projects/${projectId}`, { method: 'PATCH', body: JSON.stringify({ parcel_ids: editPlots }) });
      setEditPlots(null);
      setNotice('Plots updated. Run the checks again to screen any new plots.');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update the plots');
    }
  };

  // The project area: saved straight away (PATCH / DELETE), or built from the farms on the server.
  const saveArea = async (boundary: ProjectBoundary | null, source: BoundarySource | null) => {
    setAreaBusy(true);
    setNotice(null);
    try {
      if (boundary) {
        await esgApi(`projects/${projectId}`, { method: 'PATCH', body: JSON.stringify({ boundary, boundary_source: source }) });
      } else {
        await esgApi(`projects/${projectId}/boundary`, { method: 'DELETE' });
      }
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save the project area');
    } finally {
      setAreaBusy(false);
    }
  };
  const areaFromFarms = async () => {
    setAreaBusy(true);
    try {
      await esgApi(`projects/${projectId}/boundary/from-farms`, { method: 'POST' });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not build the area from the farms');
    } finally {
      setAreaBusy(false);
    }
  };

  const fw = framework && project ? project.by_framework[framework] : null;
  const plots = useMemo(() => fw?.plots ?? [], [fw]);
  const counts = useMemo(() => {
    const c: Record<Risk | 'none', number> = { low: 0, review: 0, high: 0, unknown: 0, none: 0 };
    for (const p of plots) c[(p.risk ?? 'none') as Risk | 'none'] += 1;
    return c;
  }, [plots]);

  const mapLayer = useMemo<GeoJSON.FeatureCollection>(() => ({
    type: 'FeatureCollection',
    features: plots.filter((p) => p.geometry).map((p) => ({
      type: 'Feature' as const,
      geometry: p.geometry as GeoJSON.Geometry,
      properties: {
        field_id: p.parcel_id, crop: p.name, color: RISK_STYLE[(p.risk ?? 'none') as Risk | 'none'].color,
        area_ha: p.area_ha ?? undefined, status: RISK_STYLE[(p.risk ?? 'none') as Risk | 'none'].label,
      },
    })),
  }), [plots]);

  if (error && !project) return <p className="px-8 py-10 text-sm text-bad">{error}</p>;
  if (!project) return <div className="grid min-h-[60vh] place-items-center text-sm text-ink-muted">Loading project…</div>;
  const running = run && (run.status === 'queued' || run.status === 'running');
  const neverRun = plots.every((p) => !Object.keys(p.checks).length);

  return (
    <div className="flex min-w-0 flex-col">
      <header className="flex flex-col gap-3 border-b border-rule bg-card px-4 py-4 sm:px-8">
        <nav aria-label="Breadcrumb" className="text-[13px] text-ink-muted">
          <Link href="/esg" className="hover:text-accent hover:underline">ESG & Carbon projects</Link>
          <span aria-hidden="true"> / </span><span className="text-ink-2">{project.name}</span>
        </nav>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1.5">
            <h1 className="font-display text-[26px] font-semibold tracking-tight text-ink">{project.name}</h1>
            <p className="text-[14px] text-ink-2">
              {[project.commodity, `${project.plots} plots`,
                project.boundary_area_ha ? `area ${project.boundary_area_ha.toLocaleString('en-IN', { maximumFractionDigits: 1 })} ha` : 'no project area yet',
                project.period_start || project.period_end ? `${fmtDay(project.period_start)} – ${fmtDay(project.period_end)}` : null,
                project.created_by ? `by ${project.created_by}` : null].filter(Boolean).join(' · ')}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Downloads projectId={projectId} framework={framework} />
            <button type="button" className={BTN_SECONDARY} onClick={() => setEditArea((v) => !v)}>
              {project.boundary ? 'Project area' : 'Add project area'}
            </button>
            <button type="button" className={BTN_SECONDARY} onClick={() => setEditPlots(project.parcel_ids)}>Edit plots</button>
            <button type="button" className={BTN_PRIMARY} onClick={() => void startChecks()} disabled={!!running || !project.plots}>
              {running ? 'Checking…' : neverRun ? 'Run checks' : 'Run checks again'}
            </button>
          </div>
        </div>
        {project.frameworks.length > 1 && (
          <div role="tablist" className="inline-flex w-fit rounded-[10px] bg-rule-soft p-[3px]">
            {project.frameworks.map((f) => (
              <button key={f} type="button" role="tab" aria-selected={framework === f} onClick={() => setFramework(f)}
                      className={`h-8 rounded-[8px] px-3 text-sm ${framework === f ? 'bg-card font-semibold text-ink shadow-card' : 'text-ink-2'}`}>
                {f.toUpperCase()}
              </button>
            ))}
          </div>
        )}
      </header>

      <div className="flex flex-col gap-5 px-4 py-5 sm:px-8">
        {error && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad">{error}</p>}
        {notice && <p className="rounded-lg bg-ok-bg px-4 py-3 text-sm text-ok">{notice}</p>}
        {running && (
          <div className="flex items-center gap-2.5 rounded-lg bg-warn-bg px-4 py-3 text-sm text-warn">
            <span className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-warn border-t-transparent" />
            <span><b>Running checks.</b> {run?.message} The page updates by itself.</span>
          </div>
        )}
        {run?.status === 'failed' && <p className="rounded-lg bg-bad-bg px-4 py-3 text-sm text-bad"><b>The checks did not finish.</b> {run.message}</p>}
        {project.hidden_plots > 0 && (
          <p className="rounded-lg border border-rule bg-card px-4 py-3 text-[13px] text-ink-2">
            {project.hidden_plots} plot(s) in this project belong to people outside your view and are not shown.
          </p>
        )}

        {(editArea || (!project.boundary && project.plots > 0 && !editPlots)) && (
          <section className="flex flex-col gap-3 rounded-[14px] border border-rule bg-card p-5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[17px] font-semibold text-ink">Project area</h2>
              {editArea && <button type="button" className={BTN_SECONDARY} onClick={() => setEditArea(false)}>Close</button>}
            </div>
            <ProjectBoundaryEditor farmIds={project.parcel_ids} boundary={project.boundary ?? null}
                                   source={project.boundary_source ?? null} outsideIds={project.plots_outside_boundary}
                                   onChange={(b, src) => void saveArea(b, src)} onUseFarms={() => void areaFromFarms()}
                                   busy={areaBusy} />
          </section>
        )}

        {(project.plots_outside_boundary?.length ?? 0) > 0 && !editArea && (
          <p className="rounded-lg bg-warn-bg px-4 py-3 text-[13px] text-warn">
            {project.plots_outside_boundary!.length} farm(s) lie outside the project area. Extend the area or remove those farms.
          </p>
        )}

        {editPlots && (
          <section className="flex flex-col gap-3 rounded-[14px] border border-rule bg-card p-5">
            <h2 className="text-[17px] font-semibold text-ink">Plots in this project</h2>
            <PlotPicker value={editPlots} onChange={setEditPlots} />
            <div className="flex gap-2">
              <button type="button" className={BTN_PRIMARY} onClick={() => void savePlots()}>Save plots</button>
              <button type="button" className={BTN_SECONDARY} onClick={() => setEditPlots(null)}>Cancel</button>
            </div>
          </section>
        )}

        <section aria-label="Summary" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(150px,1fr))]">
          {(['high', 'review', 'low', 'unknown', 'none'] as const).map((k) => (
            <div key={k} className="flex flex-col gap-1 rounded-xl border border-rule bg-card px-4 py-3.5">
              <span className="label-mono flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: RISK_STYLE[k].color }} />{RISK_STYLE[k].label}
              </span>
              <span className="font-display tabular text-[26px] font-semibold leading-tight text-ink">{counts[k]}</span>
              <span className="text-xs text-ink-muted">
                {k === 'high' ? 'field check needed' : k === 'review' ? 'specialist or team look' : k === 'low' ? 'ready for review'
                  : k === 'unknown' ? 'could not be screened' : 'run the checks'}
              </span>
            </div>
          ))}
        </section>

        <div className="grid items-start gap-4 xl:grid-cols-[1fr_1.15fr]">
          <section aria-label="Map" className="overflow-hidden rounded-[14px] border border-rule bg-card xl:sticky xl:top-4">
            <AoiMap areas={toAreas(project.boundary ?? null, project.boundary_source ?? null)} onAreasChange={() => undefined}
                    resultLayer={mapLayer} readOnly fitToResult pins
                    selectedFieldId={selected} onFieldClick={(p) => setSelected(String(p.field_id ?? '') || null)}
                    heightClass="h-[420px] xl:h-[560px]"
                    overlay={
                      <div className="rounded-[10px] bg-shell/90 px-3 py-2 text-white shadow-raised">
                        <p className="label-mono mb-1.5 text-[10px] text-brand">Plot risk</p>
                        {(['high', 'review', 'low', 'unknown', 'none'] as const).map((k) => (
                          <span key={k} className="flex items-center gap-1.5 text-[11px]">
                            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: RISK_STYLE[k].color }} />{RISK_STYLE[k].label}
                          </span>
                        ))}
                      </div>
                    } />
          </section>
          {fw && framework && (
            <Requirements rows={fw.requirements} projectId={projectId} framework={framework} plots={plots}
                          onChanged={() => void load()} />
          )}
        </div>

        {framework && <PlotTable plots={plots} framework={framework} projectId={projectId} selected={selected}
                                 onSelect={setSelected} onReviewed={() => void load()} />}

        {framework && <ProjectResults projectId={projectId} framework={framework} reloadKey={project.evidence_items} />}

        {framework === 'vm0051' && <Vm0051Calculator projectId={projectId} plots={plots} />}

        {framework && <RecordedEvidence projectId={projectId} framework={framework} plots={plots} reloadKey={project.evidence_items} />}

        <p className="text-[12.5px] leading-relaxed text-ink-muted">
          Zucarto prepares evidence for your team and an independent reviewer. It does not decide that a product is
          deforestation-free or legal, does not certify or verify, and issues no credits. Satellite screening uses global
          maps with known limits; each result states its sources and what it cannot show.
        </p>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ downloads */

function Downloads({ projectId, framework }: { projectId: string; framework: string | null }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);
  if (!framework) return null;
  const href = (format: string) => `/api/esg/projects/${projectId}/pack?framework=${framework}&format=${format}`;
  const items = [
    { f: 'csv', title: 'Evidence register (CSV)', text: 'Every item with its status, sources and limits' },
    { f: 'json', title: 'Evidence pack (JSON)', text: 'Requirements, plots and evidence for a reviewer or system' },
    { f: 'geojson', title: 'Plot geolocation (GeoJSON)', text: 'WGS84, six decimals, for the due-diligence statement' },
  ];
  const areaHref = `/api/esg/projects/${projectId}/boundary.geojson`;
  return (
    <div ref={ref} className="relative">
      <button type="button" className={BTN_SECONDARY} onClick={() => setOpen((v) => !v)} aria-haspopup="menu" aria-expanded={open}>Download ▾</button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-[1300] mt-2 w-[300px] rounded-[14px] border border-rule bg-card p-2 shadow-overlay">
          {items.map((i) => (
            <a key={i.f} role="menuitem" href={href(i.f)} target="_blank" rel="noreferrer" className="flex flex-col rounded-lg px-3 py-2 hover:bg-paper-raised">
              <span className="text-[14px] font-semibold text-ink">{i.title}</span>
              <span className="text-[12.5px] text-ink-2">{i.text}</span>
            </a>
          ))}
          <a role="menuitem" href={areaHref} target="_blank" rel="noreferrer" className="flex flex-col rounded-lg px-3 py-2 hover:bg-paper-raised">
            <span className="text-[14px] font-semibold text-ink">Project area (GeoJSON)</span>
            <span className="text-[12.5px] text-ink-2">The project outline and its farms, WGS84</span>
          </a>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ requirement checklist */

function Requirements({ rows, projectId, framework, plots, onChanged }: {
  rows: RequirementRow[]; projectId: string; framework: string; plots: PlotRow[]; onChanged: () => void;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const ready = rows.filter((r) => ['evidence_ready', 'accepted_by_team', 'evidence_attached'].includes(r.state)).length;

  const setTeam = async (id: string, status: string) => {
    await esgApi(`projects/${projectId}/requirements/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) });
    onChanged();
  };

  return (
    <section aria-label="Requirements" className="flex flex-col rounded-[14px] border border-rule bg-card">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-rule-soft px-5 py-4">
        <div>
          <h2 className="text-[17px] font-semibold text-ink">Requirement checklist</h2>
          <p className="mt-0.5 text-[13.5px] text-ink-2">What each requirement needs, what satellite data can show, and what is still open.</p>
        </div>
        <span className="text-[13px] text-ink-2"><b className="text-ink">{ready}</b> of {rows.length} with evidence</span>
      </div>
      <ul className="divide-y divide-rule-soft">
        {rows.map((r) => {
          const st = STATE_LABELS[r.state] ?? { label: r.state, tone: 'neutral' as const };
          const open = openId === r.id;
          return (
            <li key={r.id} className="px-5 py-3.5">
              <button type="button" onClick={() => setOpenId(open ? null : r.id)} className="flex w-full flex-wrap items-center gap-2 text-left">
                <span className="font-mono text-[11px] text-ink-muted">{r.ref}</span>
                <span className="min-w-0 flex-1 text-[14.5px] font-semibold text-ink">{r.title}</span>
                <span className={`rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${RS_LABEL[r.rs]?.cls}`}>{RS_LABEL[r.rs]?.label}</span>
                <span className={`rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${TONE[st.tone]}`}>{st.label}</span>
              </button>
              <div className="mt-1 text-[12.5px] text-ink-muted">
                {r.check ? `${CHECK_LABELS[r.check] ?? r.check}: ${r.parcels_covered ?? 0}/${r.parcels_total} plots checked`
                  + (r.risk_counts.high ? ` · ${r.risk_counts.high} high` : '') + (r.risk_counts.review ? ` · ${r.risk_counts.review} review` : '')
                  : `${r.attached} item(s) attached`}
                {r.team?.status && r.team.status !== 'open' ? ` · team: ${r.team.status.replace(/_/g, ' ')}` : ''}
              </div>
              {open && (
                <div className="mt-3 flex flex-col gap-2.5 rounded-[10px] bg-paper-raised px-3.5 py-3 text-[13.5px] text-ink-2">
                  <p>{r.text}</p>
                  {r.evidence_types.length > 0 && <p><b className="text-ink">Evidence:</b> {r.evidence_types.join(' · ')}</p>}
                  {r.field_task && <p><b className="text-ink">To do:</b> {r.field_task}</p>}
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-2 text-[13px]">Team status
                      <select className={INPUT} value={r.team?.status ?? 'open'} onChange={(e) => void setTeam(r.id, e.target.value)}>
                        <option value="open">Open</option>
                        <option value="in_progress">In progress</option>
                        <option value="accepted_by_team">Accepted by team</option>
                        <option value="not_applicable">Not applicable</option>
                      </select>
                    </label>
                    <button type="button" className="h-9 rounded-lg border border-rule-strong px-3 text-[13px] text-ink hover:border-ink-muted"
                            onClick={() => setAdding(adding === r.id ? null : r.id)}>Record evidence</button>
                  </div>
                  {adding === r.id && (
                    <AddEvidence projectId={projectId} framework={framework} requirementId={r.id} plots={plots}
                                 onDone={() => { setAdding(null); onChanged(); }} />
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function AddEvidence({ projectId, framework, requirementId, plots, onDone }: {
  projectId: string; framework: string; requirementId: string; plots: PlotRow[]; onDone: () => void;
}) {
  const [title, setTitle] = useState('');
  const [kind, setKind] = useState('document');
  const [reference, setReference] = useState('');
  const [note, setNote] = useState('');
  const [plot, setPlot] = useState('');
  const [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setError(null);
    try {
      await esgApi(`projects/${projectId}/evidence`, {
        method: 'POST',
        body: JSON.stringify({ framework, requirement_ids: [requirementId], kind, title, reference: reference || null,
                               note: note || null, parcel_id: plot || null }),
      });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save');
    }
  };
  return (
    <div className="grid gap-2 rounded-[10px] border border-rule bg-card p-3 sm:grid-cols-2">
      <input className={INPUT} placeholder="What it is (e.g. RoR extract, supplier register)" value={title} onChange={(e) => setTitle(e.target.value)} />
      <select className={INPUT} value={kind} onChange={(e) => setKind(e.target.value)}>
        <option value="document">Document</option>
        <option value="field">Field visit</option>
        <option value="record">Record</option>
      </select>
      <input className={INPUT} placeholder="Reference: file link, document or visit number" value={reference} onChange={(e) => setReference(e.target.value)} />
      <select className={INPUT} value={plot} onChange={(e) => setPlot(e.target.value)}>
        <option value="">Whole project</option>
        {plots.map((p) => <option key={p.parcel_id} value={p.parcel_id}>{p.name}</option>)}
      </select>
      <input className={`${INPUT} sm:col-span-2`} placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="flex items-center gap-2 sm:col-span-2">
        <button type="button" className={BTN_PRIMARY} disabled={title.trim().length < 2} onClick={() => void submit()}>Save evidence</button>
        {error && <span className="text-[13px] text-bad">{error}</span>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ plots */

function Chip({ cell }: { cell?: { verdict: string | null; risk: Risk | null } }) {
  if (!cell) return <span className="text-[12.5px] text-ink-muted">Not run</span>;
  const s = RISK_STYLE[(cell.risk ?? 'unknown') as Risk];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[12px] font-semibold ${s.bg} ${s.ink}`}>
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
      {VERDICT_LABELS[cell.verdict ?? ''] ?? cell.verdict}
    </span>
  );
}

function PlotTable({ plots, framework, projectId, selected, onSelect, onReviewed }: {
  plots: PlotRow[]; framework: string; projectId: string; selected: string | null; onSelect: (id: string | null) => void; onReviewed: () => void;
}) {
  const checks = [...new Set(plots.flatMap((p) => Object.keys(p.checks)))];
  const order = ['deforestation_free', 'geolocation', 'production_period'];
  checks.sort((a, b) => order.indexOf(a) - order.indexOf(b));
  const rank: Record<string, number> = { high: 0, unknown: 1, review: 2, low: 3 };
  const sorted = [...plots].sort((a, b) => (rank[a.risk ?? ''] ?? 4) - (rank[b.risk ?? ''] ?? 4));
  return (
    <section aria-label="Plots" className="rounded-[14px] border border-rule bg-card">
      <div className="border-b border-rule-soft px-5 py-4">
        <h2 className="text-[17px] font-semibold text-ink">Plots</h2>
        <p className="mt-0.5 text-[13.5px] text-ink-2">Highest risk first. Open a plot for its sources, limits and review.</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] border-collapse text-[14px]">
          <thead>
            <tr className="label-mono text-left text-[11px]">
              <th className="border-b border-rule px-5 py-2.5 font-medium">Plot</th>
              {checks.map((c) => <th key={c} className="border-b border-rule px-3 py-2.5 font-medium">{CHECK_LABELS[c] ?? c}</th>)}
              {!checks.length && <th className="border-b border-rule px-3 py-2.5 font-medium">Checks</th>}
            </tr>
          </thead>
          <tbody>
            {sorted.map((p) => (
              <PlotLine key={p.parcel_id} p={p} checks={checks} open={selected === p.parcel_id} framework={framework} projectId={projectId}
                        onToggle={() => onSelect(selected === p.parcel_id ? null : p.parcel_id)} onReviewed={onReviewed} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function PlotLine({ p, checks, open, framework, projectId, onToggle, onReviewed }: {
  p: PlotRow; checks: string[]; open: boolean; framework: string; projectId: string; onToggle: () => void; onReviewed: () => void;
}) {
  const [items, setItems] = useState<EvidenceItem[] | null>(null);
  useEffect(() => {
    if (!open) return;
    void esgApi<{ evidence: EvidenceItem[] }>(`projects/${projectId}/evidence?framework=${framework}&parcel_id=${p.parcel_id}`)
      .then((r) => setItems(r.evidence)).catch(() => setItems([]));
  }, [open, projectId, framework, p.parcel_id]);
  const review = async (id: string, status: string) => {
    const note = ['accepted_by_team', 'external_accepted', 'external_rejected', 'insufficient'].includes(status)
      ? window.prompt('Note for the record (optional)') ?? undefined : undefined;
    await esgApi(`evidence/${id}`, { method: 'PATCH', body: JSON.stringify({ status, note }) });
    const r = await esgApi<{ evidence: EvidenceItem[] }>(`projects/${projectId}/evidence?framework=${framework}&parcel_id=${p.parcel_id}`);
    setItems(r.evidence);
    onReviewed();
  };
  const place = [p.lgd.village, p.lgd.district, p.lgd.state].filter(Boolean).join(', ');
  return (
    <>
      <tr onClick={onToggle} className={`cursor-pointer border-b border-rule-soft align-top ${open ? 'bg-ok-bg/40' : 'hover:bg-paper-raised'}`}>
        <td className="px-5 py-3">
          <span className="font-semibold text-ink">{p.name}</span>
          <div className="text-[12.5px] text-ink-muted">{[p.crop, place, p.area_ha != null ? `${p.area_ha.toFixed(2)} ha` : null].filter(Boolean).join(' · ')}</div>
          {p.boundary?.status && p.boundary.status !== 'consistent' && p.boundary.status !== 'not_assessed' && (
            <div className="mt-1 flex items-center gap-1.5 text-[12px] text-ink-muted" title="The plot boundary check found a problem. Every check on this plot depends on the boundary; review it in Farm Monitoring.">
              Boundary <BoundaryStatusChip status={p.boundary.status} stage={p.boundary.review_stage} />
            </div>
          )}
        </td>
        {checks.map((c) => (
          <td key={c} className="px-3 py-3">
            <Chip cell={p.checks[c]} />
            {c === 'deforestation_free' && p.checks[c]?.summary && <div className="mt-1 max-w-[340px] text-[12.5px] leading-snug text-ink-2">{p.checks[c].summary}</div>}
          </td>
        ))}
        {!checks.length && <td className="px-3 py-3 text-[13px] text-ink-muted">Run the checks to screen this plot</td>}
      </tr>
      {open && (
        <tr className="border-b border-rule-soft bg-paper-raised">
          <td colSpan={Math.max(2, checks.length + 1)} className="px-5 py-4">
            {items === null ? <p className="text-[13px] text-ink-muted">Loading evidence…</p> : items.length === 0 ? (
              <p className="text-[13px] text-ink-2">No evidence for this plot yet.</p>
            ) : (
              <div className="grid gap-3 lg:grid-cols-2">
                {items.map((e) => (
                  <div key={e.evidence_id} className="flex flex-col gap-1.5 rounded-[10px] border border-rule bg-card p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-[14px] font-semibold text-ink">{e.title}</span>
                      {e.check && <Chip cell={{ verdict: e.verdict ?? null, risk: (e.result?.risk ?? 'unknown') as Risk }} />}
                    </div>
                    {e.result?.summary && <p className="text-[13.5px] text-ink-2">{e.result.summary}</p>}
                    {!!e.result?.series && typeof e.result.series === 'object' && (
                      <SiSparkline series={e.result.series as Record<string, number>} start={e.result.start_year as number | undefined} />
                    )}
                    {!!e.result?.hazards && <Hazards hazards={e.result.hazards as Record<string, Hazard>} />}
                    {Array.isArray(e.result?.events) && (e.result.events as BurnEvent[]).length > 0 && (
                      <BurnEvents events={e.result.events as BurnEvent[]} />
                    )}
                    {Array.isArray(e.result?.seasons) && (e.result.seasons as RiceSeason[]).length > 0 && (
                      <RiceSeasons seasons={e.result.seasons as RiceSeason[]} />
                    )}
                    {e.result?.reference && <p className="text-[13px] text-ink-2">Reference: {String(e.result.reference)}</p>}
                    {(e.provenance?.datasets ?? []).length > 0 && (
                      <p className="text-[12.5px] text-ink-muted">
                        Sources: {(e.provenance.datasets ?? []).map((d) => `${d.name ?? d.id} (${d.id}, ${d.resolution_m} m)`).join('; ')}
                      </p>
                    )}
                    {e.provenance?.source && !(e.provenance?.datasets ?? []).length && <p className="text-[12.5px] text-ink-muted">Source: {e.provenance.source}</p>}
                    {e.limitation && <p className="text-[12.5px] italic text-ink-muted">Limits: {e.limitation}</p>}
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-2">
                      <select className={INPUT} value={e.status} onChange={(ev) => void review(e.evidence_id, ev.target.value)}>
                        {[...new Set([e.status, ...REVIEW_CHOICES])].map((s) => <option key={s} value={s}>{EVIDENCE_STATUS_LABELS[s] ?? s}</option>)}
                      </select>
                      {e.reviewed_by && <span>reviewed by {e.reviewed_by}{e.review_note ? `: ${e.review_note}` : ''}</span>}
                      <span className="ml-auto text-ink-muted">{fmtDay(e.created_at)}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ recorded evidence */

function RecordedEvidence({ projectId, framework, plots, reloadKey }: { projectId: string; framework: string; plots: PlotRow[]; reloadKey: number }) {
  const [items, setItems] = useState<EvidenceItem[] | null>(null);
  useEffect(() => {
    void esgApi<{ evidence: EvidenceItem[] }>(`projects/${projectId}/evidence?framework=${framework}`)
      .then((r) => setItems(r.evidence.filter((e) => !e.check))).catch(() => setItems([]));
  }, [projectId, framework, reloadKey]);
  const names = new Map(plots.map((p) => [p.parcel_id, p.name]));
  if (!items?.length) return null;
  return (
    <section aria-label="Recorded evidence" className="rounded-[14px] border border-rule bg-card">
      <div className="border-b border-rule-soft px-5 py-4">
        <h2 className="text-[17px] font-semibold text-ink">Documents and field records</h2>
        <p className="mt-0.5 text-[13.5px] text-ink-2">Evidence your team recorded against the requirements.</p>
      </div>
      <ul className="divide-y divide-rule-soft">
        {items.map((e) => (
          <li key={e.evidence_id} className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3 text-[14px]">
            <span>
              <b className="text-ink">{e.title}</b>
              <span className="ml-2 font-mono text-[11px] text-ink-muted">{e.requirement_ids.join(', ')}</span>
              <span className="block text-[12.5px] text-ink-2">
                {[e.kind, e.parcel_id ? names.get(e.parcel_id) ?? e.parcel_id : 'whole project', e.result?.reference ? `ref ${String(e.result.reference)}` : null,
                  e.created_by].filter(Boolean).join(' · ')}
              </span>
            </span>
            <span className="text-[12.5px] text-ink-2">{EVIDENCE_STATUS_LABELS[e.status] ?? e.status}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------------ evidence visuals */

interface RiceSeason { establishment: string; peak: string; harvest_estimate: string | null; cultivation_days_estimate: number | null }

/** Stocking index by year, with the project start marked: the VM0047 trend at a glance. */
function SiSparkline({ series, start }: { series: Record<string, number>; start?: number }) {
  const pts = Object.entries(series).map(([y, v]) => [Number(y), v] as const).sort((a, b) => a[0] - b[0]);
  if (pts.length < 2) return null;
  const W = 320, H = 70, P = 6;
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const sx = (x: number) => P + ((x - x0) / Math.max(1, x1 - x0)) * (W - 2 * P);
  const sy = (y: number) => H - P - ((y - y0) / Math.max(1e-6, y1 - y0)) * (H - 2 * P);
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join('');
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-[70px] w-full max-w-[360px]" role="img"
           aria-label={`Stocking index ${x0}-${x1}, from ${ys[0].toFixed(2)} to ${ys[ys.length - 1].toFixed(2)}`}>
        {start != null && start >= x0 && start <= x1 && (
          <line x1={sx(start)} x2={sx(start)} y1={P} y2={H - P} stroke="#A3540C" strokeDasharray="3 3" />
        )}
        <path d={d} fill="none" stroke="#1D6B45" strokeWidth={2} />
        {pts.map((p) => <circle key={p[0]} cx={sx(p[0])} cy={sy(p[1])} r={2.2} fill="#1D6B45" />)}
      </svg>
      <p className="text-[11.5px] text-ink-muted">{x0}–{x1}{start != null ? ` · dashed: project start ${start}` : ''} · NDVI {y0.toFixed(2)}–{y1.toFixed(2)}</p>
    </div>
  );
}

function RiceSeasons({ seasons }: { seasons: RiceSeason[] }) {
  return (
    <ul className="flex flex-col gap-1 text-[12.5px] text-ink-2">
      {seasons.map((s) => (
        <li key={s.establishment}>
          <b className="text-ink">Established {fmtDay(s.establishment)}</b> · canopy peak {fmtDay(s.peak)} ·{' '}
          {s.harvest_estimate ? `harvest about ${fmtDay(s.harvest_estimate)} (${s.cultivation_days_estimate} days)` : 'harvest not visible (another crop follows)'}
        </li>
      ))}
    </ul>
  );
}

/* ------------------------------------------------------------------ project-level results */

interface PbResult {
  summary?: string; k?: number; sdm?: number[]; match_valid?: boolean; project_plots?: number; candidates?: number;
  pb?: number; credit_share?: number; z?: number; significant?: boolean; years_used?: number[]; start_year?: number;
  slopes?: { control: { slope: number }; project: { slope: number } };
  series?: { project: Record<string, number>; control: Record<string, number> };
  context?: { biome?: string; ecoregion?: string; state?: string; radius_km?: number };
}

/** Results that belong to the whole project (VM0047 performance benchmark). */
function ProjectResults({ projectId, framework, reloadKey }: { projectId: string; framework: string; reloadKey: number }) {
  const [items, setItems] = useState<EvidenceItem[]>([]);
  useEffect(() => {
    void esgApi<{ evidence: EvidenceItem[] }>(`projects/${projectId}/evidence?framework=${framework}`)
      .then((r) => setItems(r.evidence.filter((e) => e.check && !e.parcel_id))).catch(() => setItems([]));
  }, [projectId, framework, reloadKey]);
  if (!items.length) return null;
  return (
    <>
      {items.map((e) => {
        const r = e.result as unknown as PbResult & PortfolioResult;
        return (
          <section key={e.evidence_id} aria-label={e.title} className="flex flex-col gap-3 rounded-[14px] border border-rule bg-card p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[17px] font-semibold text-ink">{e.title}</h2>
              <Chip cell={{ verdict: e.verdict ?? null, risk: (e.result?.risk ?? 'unknown') as Risk }} />
            </div>
            {r.summary && <p className="text-[14px] text-ink-2">{r.summary}</p>}
            {r.pb != null && (
              <div className="grid gap-3 sm:grid-cols-4">
                <Num label="Performance benchmark (PB)" value={r.pb.toFixed(3)} />
                <Num label="Creditable share (1 − PB)" value={`${Math.round((r.credit_share ?? 0) * 100)}%`} />
                <Num label="Z (|Z| ≥ 1.96 significant)" value={String(r.z)} />
                <Num label="Matched plots" value={`${r.project_plots} × k=${r.k}`} />
              </div>
            )}
            {r.series && <PbChart series={r.series} start={r.start_year} />}
            {r.by_district && <Portfolio r={r} />}
            {e.check === 'performance_benchmark' && (
              <p className="text-[12.5px] text-ink-muted">
                {r.context?.ecoregion ? `Donor pool: ${r.context.ecoregion} (${r.context.biome}), ${r.context.state}, within ${r.context.radius_km} km. ` : ''}
                {r.sdm ? `Match quality SDM ${r.sdm.join(', ')} (each must be 0.25 or less). ` : ''}
                Removals = field-measured stock change × (1 − PB) × (1 − uncertainty) − leakage (Eq. 32).
              </p>
            )}
            {e.limitation && <p className="text-[12.5px] italic text-ink-muted">Limits: {e.limitation}</p>}
          </section>
        );
      })}
    </>
  );
}

function Num({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5 rounded-[10px] bg-paper-raised px-3 py-2.5">
      <span className="label-mono text-[10.5px]">{label}</span>
      <span className="font-display tabular text-[20px] font-semibold text-ink">{value}</span>
    </div>
  );
}

/** Project vs matched-control stocking index by year, project start dashed. */
function PbChart({ series, start }: { series: { project: Record<string, number>; control: Record<string, number> }; start?: number }) {
  const ys = [...new Set([...Object.keys(series.project), ...Object.keys(series.control)])].map(Number).sort((a, b) => a - b);
  if (ys.length < 2) return null;
  const vals = [...Object.values(series.project), ...Object.values(series.control)];
  const W = 640, H = 180, P = 28;
  const x0 = ys[0], x1 = ys[ys.length - 1], v0 = Math.min(...vals), v1 = Math.max(...vals);
  const sx = (x: number) => P + ((x - x0) / Math.max(1, x1 - x0)) * (W - 2 * P);
  const sy = (v: number) => H - P - ((v - v0) / Math.max(1e-6, v1 - v0)) * (H - 2 * P);
  const path = (s: Record<string, number>) => ys.filter((y) => s[String(y)] != null)
    .map((y, i) => `${i ? 'L' : 'M'}${sx(y).toFixed(1)},${sy(s[String(y)]).toFixed(1)}`).join('');
  return (
    <div>
      <div className="mb-1 flex gap-4 text-[12.5px] text-ink-2">
        <span className="flex items-center gap-1.5"><span className="inline-block h-0 w-4 border-t-2 border-[#1D6B45]" />Project plots</span>
        <span className="flex items-center gap-1.5"><span className="inline-block h-0 w-4 border-t-2 border-dashed border-[#8C98A4]" />Matched controls (weighted)</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full max-w-[720px]" role="img" aria-label="Stocking index of project and control plots by year">
        {start != null && <line x1={sx(start)} x2={sx(start)} y1={P / 2} y2={H - P} stroke="#A3540C" strokeDasharray="4 3" />}
        <path d={path(series.control)} fill="none" stroke="#8C98A4" strokeWidth={2} strokeDasharray="5 4" />
        <path d={path(series.project)} fill="none" stroke="#1D6B45" strokeWidth={2.2} />
        {ys.filter((_, i) => i % 2 === 0 || ys.length < 8).map((y) => (
          <text key={y} x={sx(y)} y={H - 8} textAnchor="middle" fontSize={11} fill="#5F6F68">{y}</text>
        ))}
        <text x={4} y={sy(v1) + 4} fontSize={11} fill="#5F6F68">{v1.toFixed(2)}</text>
        <text x={4} y={sy(v0)} fontSize={11} fill="#5F6F68">{v0.toFixed(2)}</text>
      </svg>
    </div>
  );
}

interface BurnEvent { between: [string, string]; dnbr: number; fire_detections: string[]; confirmed: boolean; period: string }

function BurnEvents({ events }: { events: BurnEvent[] }) {
  return (
    <ul className="flex flex-col gap-1 text-[12.5px] text-ink-2">
      {events.map((e) => (
        <li key={e.between.join()}>
          <b className={e.confirmed ? 'text-bad' : 'text-ink'}>{e.confirmed ? 'Burn scar + fire' : 'Burn scar'}</b>{' '}
          between {fmtDay(e.between[0])} and {fmtDay(e.between[1])} · dNBR {e.dnbr}
          {e.fire_detections.length ? ` · FIRMS ${e.fire_detections.map((d) => fmtDay(d)).join(', ')}` : ''}
          <span className="ml-1 text-ink-muted">({e.period === 'baseline' ? 'before the project start' : 'project period'})</span>
        </li>
      ))}
    </ul>
  );
}

/* ------------------------------------------------------------------ climate risk */

interface Hazard { score: number | null; level: Risk | 'medium' | null; value?: number; metric: string; change?: number | null }
interface PortfolioResult {
  farms?: number; mean_index?: number; share_area_high?: number | null; area_ha?: number;
  by_level?: { low: number; medium: number; high: number };
  by_district?: Array<{ district: string; farms: number; area_ha: number; mean_index: number; high: number }>;
}

const LEVEL_COLOR: Record<string, string> = { low: '#2E8B57', medium: '#D9B23A', high: '#C2410C' };
const HAZARD_LABEL: Record<string, string> = { drought: 'Drought', heat: 'Extreme heat', heavy_rain: 'Heavy rain', flood: 'Flood / waterlogging' };

function Hazards({ hazards }: { hazards: Record<string, Hazard> }) {
  return (
    <ul className="flex flex-col gap-1.5">
      {Object.entries(hazards).map(([name, h]) => (
        <li key={name} className="grid grid-cols-[120px_1fr_auto] items-center gap-2 text-[12.5px]">
          <span className="text-ink">{HAZARD_LABEL[name] ?? name}</span>
          <span className="h-2 overflow-hidden rounded-full bg-rule-soft" title={h.metric}>
            {h.score != null && <span className="block h-2 rounded-full" style={{ width: `${h.score}%`, background: LEVEL_COLOR[h.level ?? 'low'] }} />}
          </span>
          <span className="tabular text-ink-2">{h.value ?? '—'} <span className="text-ink-muted">{h.level ?? 'no data'}</span></span>
        </li>
      ))}
    </ul>
  );
}

function Portfolio({ r }: { r: PortfolioResult }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 sm:grid-cols-4">
        <Num label="Mean exposure index" value={String(r.mean_index)} />
        <Num label="High exposure farms" value={`${r.by_level?.high ?? 0} of ${r.farms ?? 0}`} />
        <Num label="Area at high exposure" value={r.share_area_high != null ? `${Math.round(r.share_area_high * 100)}%` : '—'} />
        <Num label="Area screened" value={`${r.area_ha ?? 0} ha`} />
      </div>
      <table className="w-full max-w-[720px] text-[13px]">
        <thead>
          <tr className="label-mono text-left text-[11px]">
            <th className="border-b border-rule py-1.5">District</th><th className="border-b border-rule">Farms</th>
            <th className="border-b border-rule">Area ha</th><th className="border-b border-rule">Mean index</th><th className="border-b border-rule">High</th>
          </tr>
        </thead>
        <tbody>
          {(r.by_district ?? []).map((d) => (
            <tr key={d.district} className="border-b border-rule-soft">
              <td className="py-1.5 text-ink">{d.district}</td><td>{d.farms}</td><td>{d.area_ha}</td>
              <td className="font-semibold">{d.mean_index}</td><td>{d.high}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
