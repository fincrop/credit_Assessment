'use client';

/**
 * VM0051 v1.1 QA3 soil-methane calculator: strata (or one row per plot) with baseline and
 * project water regimes, season length and straw; IPCC factors from the framework data.
 * Shows every factor used and saves the result as evidence. Indicative, never credits.
 */

import { useEffect, useMemo, useState } from 'react';
import { esgApi, type PlotRow } from '../_lib/esg';

interface Params {
  sf_water: Record<string, number>;
  sf_preseason: Record<string, number>;
  efc_tier1: Record<string, number>;
  cf_organic: Record<string, number>;
  gwp_ch4_default: number;
  baseline_straw_t_ha: number;
}

interface Scenario { water_regime: string; preseason: string; cultivation_days: number; straw_type: string; straw_t_ha: number }
interface Unit { name: string; area_ha: number; baseline: Scenario; project: Scenario }

interface ScenarioOut { sf_water: number; sf_preseason: number; sf_organic: number; ef_kg_ch4_ha_day: number; emissions_t_co2e_ha: number }
interface CalcOut {
  units: Array<{ name: string; area_ha: number; baseline: ScenarioOut; project: ScenarioOut; reduction_t_co2e_ha: number; reduction_t_co2e: number }>;
  gross_reduction_t_co2e: number;
  small_project: boolean;
  uncertainty_deduction: number | null;
  net_reduction_t_co2e: number | null;
  notes: string[];
  disclaimer: string;
}

const REGIME_LABEL: Record<string, string> = {
  continuous: 'Continuous flooding', single_drainage: 'Single drainage', multiple_drainage: 'Multiple drainage / AWD',
};
const PRE_LABEL: Record<string, string> = {
  not_flooded_lt_180d: 'Not flooded < 180 d (double crop)', not_flooded_gt_180d: 'Not flooded > 180 d (single crop)',
};
const INPUT = 'h-9 rounded-lg border border-rule-strong bg-card px-2 text-[13px] text-ink outline-none focus:border-accent';

// A typical transplanted-rice season; the radar check's estimate and farmer records refine it.
const TYPICAL_SEASON_DAYS = 120;

function unitsFromPlots(params: Params, plots: PlotRow[]): Unit[] {
  return plots.map((p) => {
    const base: Scenario = { water_regime: 'continuous', preseason: 'not_flooded_lt_180d', cultivation_days: TYPICAL_SEASON_DAYS,
                             straw_type: 'straw_gt_30d', straw_t_ha: params.baseline_straw_t_ha };
    return { name: p.name, area_ha: Number((p.area_ha ?? 1).toFixed(3)), baseline: base, project: { ...base, water_regime: 'multiple_drainage' } };
  });
}

export function Vm0051Calculator({ projectId, plots }: { projectId: string; plots: PlotRow[] }) {
  const [params, setParams] = useState<Params | null>(null);
  const [units, setUnits] = useState<Unit[]>([]);
  const [efcKey, setEfcKey] = useState('south_asia');
  const [efcCustom, setEfcCustom] = useState('');
  const [efcSource, setEfcSource] = useState('');
  const [gwp, setGwp] = useState('28');
  const [out, setOut] = useState<CalcOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    void esgApi<{ parameters: Params }>('frameworks/vm0051').then((d) => {
      setParams(d.parameters);
      setGwp(String(d.parameters.gwp_ch4_default));
    }).catch(() => setError('Could not load the VM0051 factors'));
  }, []);

  const fromPlots = () => {
    if (!params) return;
    setUnits(unitsFromPlots(params, plots));
    setOut(null);
  };
  // Start from the project's plots once the factors are in (and again when the plot count
  // changes while the list is empty); adjusted while rendering, not in an effect.
  const seedKey = params ? plots.length : -1;
  const [seededFor, setSeededFor] = useState(-1);
  if (seededFor !== seedKey) {
    setSeededFor(seedKey);
    if (params && plots.length && !units.length) {
      setUnits(unitsFromPlots(params, plots));
      setOut(null);
    }
  }

  const efc = efcKey === 'custom' ? Number(efcCustom) : params?.efc_tier1[efcKey];
  const source = efcKey === 'custom' ? efcSource : `IPCC 2019 Refinement Table 5.11 Tier 1 (${efcKey.replace('_', ' ')})`;
  const total = useMemo(() => units.reduce((n, u) => n + (u.area_ha || 0), 0), [units]);

  const set = (i: number, side: 'baseline' | 'project' | null, key: string, value: string | number) => {
    setUnits((cur) => cur.map((u, k) => {
      if (k !== i) return u;
      if (!side) return { ...u, [key]: value } as Unit;
      return { ...u, [side]: { ...u[side], [key]: value } };
    }));
    setOut(null);
    setSaved(false);
  };

  const run = async () => {
    setError(null);
    setSaved(false);
    try {
      const body = {
        efc, efc_source: source, gwp_ch4: Number(gwp),
        units: units.map((u) => ({
          name: u.name, area_ha: u.area_ha,
          baseline: { water_regime: u.baseline.water_regime, preseason: u.baseline.preseason, cultivation_days: u.baseline.cultivation_days,
                      amendments: u.baseline.straw_t_ha ? [{ type: u.baseline.straw_type, rate_t_ha: u.baseline.straw_t_ha }] : [] },
          project: { water_regime: u.project.water_regime, preseason: u.project.preseason, cultivation_days: u.project.cultivation_days,
                     amendments: u.project.straw_t_ha ? [{ type: u.project.straw_type, rate_t_ha: u.project.straw_t_ha }] : [] },
        })),
      };
      setOut(await esgApi<CalcOut>('calc/vm0051', { method: 'POST', body: JSON.stringify(body) }));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not calculate');
    }
  };

  const save = async () => {
    if (!out) return;
    try {
      await esgApi(`projects/${projectId}/evidence`, {
        method: 'POST',
        body: JSON.stringify({
          framework: 'vm0051', requirement_ids: ['VM51-QA3'], kind: 'calculation',
          title: `QA3 methane estimate: ${out.gross_reduction_t_co2e.toFixed(1)} t CO2e/yr gross`,
          reference: `EFc ${efc} kg CH4/ha/day (${source}); GWP ${gwp}`,
          note: `${units.length} unit(s), ${total.toFixed(2)} ha. ${out.net_reduction_t_co2e != null ? `After ${(out.uncertainty_deduction ?? 0) * 100}% uncertainty: ${out.net_reduction_t_co2e.toFixed(1)} t CO2e/yr. ` : ''}${out.disclaimer}`,
        }),
      });
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save');
    }
  };

  if (!params) return null;
  return (
    <section aria-label="VM0051 calculator" className="flex flex-col gap-4 rounded-[14px] border border-rule bg-card p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-[17px] font-semibold text-ink">Methane reduction estimate (VM0051 QA3)</h2>
          <p className="mt-0.5 text-[13.5px] text-ink-2">
            Soil methane only, with IPCC 2019 default factors (Eq. 6–8). Indicative for planning and review; an independent VVB decides what is credited.
          </p>
        </div>
        <button type="button" className="h-9 rounded-lg border border-rule-strong px-3 text-[13px] text-ink hover:border-ink-muted" onClick={fromPlots}>
          One row per plot
        </button>
      </div>

      <div className="flex flex-wrap items-end gap-3 text-[13px]">
        <label className="flex flex-col gap-1">Emission factor EFc (kg CH4/ha/day)
          <select className={INPUT} value={efcKey} onChange={(e) => { setEfcKey(e.target.value); setOut(null); }}>
            {Object.entries(params.efc_tier1).map(([k, v]) => <option key={k} value={k}>{k.replace('_', ' ')}: {v} (IPCC Tier 1)</option>)}
            <option value="custom">Country-specific value…</option>
          </select>
        </label>
        {efcKey === 'custom' && (
          <>
            <label className="flex flex-col gap-1">Value<input className={`${INPUT} w-24`} value={efcCustom} onChange={(e) => setEfcCustom(e.target.value)} /></label>
            <label className="flex flex-col gap-1">Source<input className={`${INPUT} w-64`} value={efcSource} onChange={(e) => setEfcSource(e.target.value)} placeholder="Publication or national inventory" /></label>
          </>
        )}
        <label className="flex flex-col gap-1">GWP of CH4 (from the VCS Standard)<input className={`${INPUT} w-24`} value={gwp} onChange={(e) => setGwp(e.target.value)} /></label>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full min-w-[980px] border-collapse text-[13px]">
          <thead>
            <tr className="label-mono text-left text-[11px]">
              <th className="border-b border-rule px-2 py-2 font-medium">Unit</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Area ha</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Baseline regime</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Project regime</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Pre-season</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Days (base / project)</th>
              <th className="border-b border-rule px-2 py-2 font-medium">Straw t/ha</th>
              <th className="border-b border-rule px-2 py-2 font-medium" />
            </tr>
          </thead>
          <tbody>
            {units.map((u, i) => (
              <tr key={i} className="border-b border-rule-soft">
                <td className="px-2 py-2"><input className={`${INPUT} w-36`} value={u.name} onChange={(e) => set(i, null, 'name', e.target.value)} /></td>
                <td className="px-2 py-2"><input className={`${INPUT} w-20`} type="number" step="0.01" value={u.area_ha} onChange={(e) => set(i, null, 'area_ha', Number(e.target.value))} /></td>
                {(['baseline', 'project'] as const).map((side) => (
                  <td key={side} className="px-2 py-2">
                    <select className={INPUT} value={u[side].water_regime} onChange={(e) => set(i, side, 'water_regime', e.target.value)}>
                      {Object.keys(params.sf_water).map((k) => <option key={k} value={k}>{REGIME_LABEL[k] ?? k} ({params.sf_water[k]})</option>)}
                    </select>
                  </td>
                ))}
                <td className="px-2 py-2">
                  <select className={INPUT} value={u.baseline.preseason} onChange={(e) => { set(i, 'baseline', 'preseason', e.target.value); set(i, 'project', 'preseason', e.target.value); }}>
                    {Object.keys(params.sf_preseason).map((k) => <option key={k} value={k}>{PRE_LABEL[k] ?? k}</option>)}
                  </select>
                </td>
                <td className="px-2 py-2">
                  <div className="flex gap-1">
                    <input className={`${INPUT} w-16`} type="number" value={u.baseline.cultivation_days} onChange={(e) => set(i, 'baseline', 'cultivation_days', Number(e.target.value))} />
                    <input className={`${INPUT} w-16`} type="number" value={u.project.cultivation_days} onChange={(e) => set(i, 'project', 'cultivation_days', Number(e.target.value))} />
                  </div>
                </td>
                <td className="px-2 py-2">
                  <input className={`${INPUT} w-16`} type="number" step="0.5" value={u.baseline.straw_t_ha}
                         onChange={(e) => { set(i, 'baseline', 'straw_t_ha', Number(e.target.value)); set(i, 'project', 'straw_t_ha', Number(e.target.value)); }} />
                </td>
                <td className="px-2 py-2 text-right">
                  <button type="button" className="text-[12px] text-bad hover:underline" onClick={() => setUnits((c) => c.filter((_, k) => k !== i))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[12.5px] text-ink-muted">
        Straw is incorporated more than 30 days before cultivation (IPCC conversion factor {params.cf_organic.straw_gt_30d}); VM0051 assumes 5 t/ha in the baseline.
        Season length: confirm against farmer records (the radar check gives an estimate).
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={!units.length || !efc} onClick={() => void run()}
                className="inline-flex h-10 items-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50">
          Calculate
        </button>
        {out && <button type="button" onClick={() => void save()} disabled={saved}
                        className="inline-flex h-10 items-center rounded-lg border border-rule-strong px-4 text-sm text-ink hover:border-ink-muted disabled:opacity-60">
          {saved ? 'Saved as evidence' : 'Save as evidence (VM51-QA3)'}
        </button>}
        {error && <span className="text-[13px] text-bad">{error}</span>}
      </div>

      {out && (
        <div className="flex flex-col gap-3 rounded-[12px] bg-paper-raised p-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <Big label="Gross reduction" value={`${out.gross_reduction_t_co2e.toFixed(1)} t CO2e / yr`} />
            <Big label="Uncertainty deduction" value={out.uncertainty_deduction != null ? `${(out.uncertainty_deduction * 100).toFixed(0)}%` : 'Eq. 38 needed'} />
            <Big label="After deduction" value={out.net_reduction_t_co2e != null ? `${out.net_reduction_t_co2e.toFixed(1)} t CO2e / yr` : '—'} />
          </div>
          <table className="w-full text-[13px]">
            <thead><tr className="label-mono text-left text-[11px]">
              <th className="py-1">Unit</th><th>EF base → project (kg CH4/ha/d)</th><th>t CO2e/ha base → project</th><th>Reduction t CO2e</th>
            </tr></thead>
            <tbody>
              {out.units.map((u) => (
                <tr key={u.name} className="border-t border-rule-soft">
                  <td className="py-1.5">{u.name}</td>
                  <td>{u.baseline.ef_kg_ch4_ha_day} → {u.project.ef_kg_ch4_ha_day}</td>
                  <td>{u.baseline.emissions_t_co2e_ha} → {u.project.emissions_t_co2e_ha}</td>
                  <td className="font-semibold">{u.reduction_t_co2e}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="list-disc pl-5 text-[12.5px] text-ink-2">{out.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          <p className="text-[12.5px] italic text-ink-muted">{out.disclaimer}</p>
        </div>
      )}
    </section>
  );
}

function Big({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="label-mono">{label}</span>
      <span className="font-display tabular text-[20px] font-semibold text-ink">{value}</span>
    </div>
  );
}
