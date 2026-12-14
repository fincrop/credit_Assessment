/**
 * The yield lines side by side (S7): the anchored / reference index and the radiation-use estimate,
 * and their published median when both give t/ha. Shared by the parcel page and the field cards.
 * Every line says it is not field-calibrated.
 */

export interface RadiationUse {
  basis?: string; kind?: 'attainable' | string; yield_t_ha?: number | null; yield_p10?: number; yield_p90?: number;
  biomass_t_ha?: number; rue_g_per_mj?: number; harvest_index?: number; product?: string | null;
  observed_season_share?: number; water_scalar_mean?: number | null; label?: string; note?: string;
}
export interface YieldEstimate {
  basis?: string; yield_index?: number | null; index_p10?: number | null; index_p90?: number | null;
  yield_t_ha?: number | null; yield_p10?: number | null; yield_p90?: number | null; observed_window_share?: number | null;
  label?: string | null; note?: string | null;
  radiation_use?: RadiationUse | null;
  combined?: { yield_t_ha: number; yield_p10: number; yield_p90: number; disagreement_pct?: number | null; label?: string } | null;
}

const BASIS: Record<string, string> = {
  district_anchored: 'District-anchored index',
  index_only: 'Index vs nearby same-crop fields',
  reference_curve: "Index vs the crop's expected curve",
  radiation_use: 'Attainable (light and water)',
};

/** Short lines for a tile; the full table is YieldEstimatorsTable. */
export function radiationUseLine(y?: YieldEstimate | null): string | null {
  const r = y?.radiation_use;
  if (!r || r.basis !== 'radiation_use' || r.yield_t_ha == null) return null;
  return `Attainable ${r.yield_t_ha} t/ha${r.product ? ` ${r.product}` : ''}${(r.observed_season_share ?? 1) < 1 ? ' (forecast)' : ''}`;
}

export function yieldTitle(y?: YieldEstimate | null): string | undefined {
  if (!y) return undefined;
  const out: string[] = [];
  if (y.yield_index != null) out.push(`${BASIS[y.basis ?? ''] ?? y.basis}: ${Math.round(y.yield_index * 100)}%${y.yield_t_ha != null ? ` = ${y.yield_t_ha} t/ha` : ''}`);
  const r = y.radiation_use;
  if (r?.basis === 'radiation_use' && r.yield_t_ha != null) {
    out.push(`Attainable for this season's light and water: ${r.yield_t_ha} t/ha ${r.product ?? ''} (${r.yield_p10}–${r.yield_p90}), not an expected harvest; ${r.biomass_t_ha} t/ha dry matter × harvest index ${r.harvest_index}, RUE ${r.rue_g_per_mj} g/MJ${r.water_scalar_mean != null ? `, water scalar ${r.water_scalar_mean}` : ''}; ${Math.round((r.observed_season_share ?? 0) * 100)}% of the season observed`);
  }
  if (y.combined) out.push(`Published median ${y.combined.yield_t_ha} t/ha (${y.combined.yield_p10}–${y.combined.yield_p90})${y.combined.disagreement_pct != null ? `; the two lines differ by ${y.combined.disagreement_pct}%` : ''}`);
  out.push('Not field-calibrated.');
  return out.join('\n');
}

export function YieldEstimatorsTable({ y }: { y?: YieldEstimate | null }) {
  if (!y) return null;
  const r = y.radiation_use;
  const rows: Array<{ k: string; v: string; band?: string }> = [];
  if (y.yield_index != null) {
    rows.push({ k: BASIS[y.basis ?? ''] ?? y.basis ?? 'Index', v: `${Math.round(y.yield_index * 100)}%${y.yield_t_ha != null ? ` · ${y.yield_t_ha} t/ha` : ''}`,
      band: y.yield_t_ha != null && y.yield_p10 != null ? `${y.yield_p10}–${y.yield_p90} t/ha`
        : y.index_p10 != null ? `${Math.round(y.index_p10 * 100)}–${Math.round((y.index_p90 ?? 0) * 100)}%` : undefined });
  }
  if (r?.basis === 'radiation_use' && r.yield_t_ha != null) {
    rows.push({ k: `Attainable, light and water${r.product ? ` (${r.product})` : ''}`, v: `${r.yield_t_ha} t/ha${(r.observed_season_share ?? 1) < 1 ? ' forecast' : ''}`,
      band: `${r.yield_p10}–${r.yield_p90} t/ha` });
  } else if (r?.basis === 'not_available') {
    rows.push({ k: 'Attainable, light and water', v: 'not available', band: r.note });
  }
  if (y.combined) rows.push({ k: 'Published median', v: `${y.combined.yield_t_ha} t/ha`, band: `${y.combined.yield_p10}–${y.combined.yield_p90} t/ha` });
  if (!rows.length) return null;
  return (
    <div className="grid grid-cols-[auto_auto_1fr] gap-x-3 gap-y-0.5 text-[12.5px]">
      {rows.map((row) => (
        <div key={row.k} className="contents">
          <span className="text-ink-muted">{row.k}</span>
          <span className="font-medium tabular-nums text-ink">{row.v}</span>
          <span className="text-ink-2">{row.band ?? ''}</span>
        </div>
      ))}
      <span className="col-span-3 mt-0.5 text-[11.5px] text-ink-muted">
        Not field-calibrated{y.combined?.disagreement_pct != null ? `; the two lines differ by ${y.combined.disagreement_pct}%` : ''}.
        {r?.kind === 'attainable' ? " The attainable line is what this season's light and water allow, not an expected harvest; it is not averaged in until calibrated on farm yields." : ''}
      </span>
    </div>
  );
}
