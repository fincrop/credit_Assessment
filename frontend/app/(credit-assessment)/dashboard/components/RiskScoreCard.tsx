'use client';

import type { AssessmentPayload, FarmAssessment, ReasonCode } from '../../../types/assessment';
import { useRiskView } from '../../_lib/useRiskView';
import { terminalStateOfFarm } from '../../_lib/terminalState';
import {
  cviMethodLabel,
  cviVersionOfPayload,
  formatScoreOne,
  resolveWeights,
  subIndexLabel,
  subIndexSource,
  SUBSTANTIVE_SUBINDEX_KEYS,
} from '../../_lib/formatRisk';
import {
  toKbsScore,
  kbsBandForScore,
  bandChipStyle,
  scoreColor,
  bandCardSurface,
  KBS_MAX,
} from '../../../lib/kbsScore';
import { KbsGauge } from './KbsGauge';

function PillarIcon({ kind }: { kind: string }) {
  const common = 'w-3 h-3 text-ink-muted shrink-0';
  switch (kind) {
    case 'landuse':
      return (
        <svg className={common} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M12 21s-7-4.5-7-11a7 7 0 1 1 14 0c0 6.5-7 11-7 11z" />
          <circle cx="12" cy="10" r="2.5" />
        </svg>
      );
    case 'vigor':
      return (
        <svg className={common} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M5 19c4-2 6-6 7-12 4 2 6 6 7 12" />
          <path d="M12 7v12" />
        </svg>
      );
    case 'stability':
      return (
        <svg className={common} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M12 3l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V7l8-4z" />
        </svg>
      );
    case 'weather':
      return (
        <svg className={common} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M7 16a4 4 0 1 1 1.2-7.8A5 5 0 0 1 18 11a3.5 3.5 0 0 1-.2 7H7z" />
          <path d="M9 19v2M12 18v3M15 19v2" />
        </svg>
      );
    default:
      return null;
  }
}

function plotHoldingStats(
  farms: FarmAssessment[] | undefined,
  nTotal: number | null | undefined,
  reasonCodes: ReasonCode[]
) {
  const list = farms || [];
  let total = nTotal ?? (list.length || 0);
  let ownedScored = 0;
  let leasedDown = 0;

  for (const f of list) {
    if (!f.included) continue;
    const leased =
      f.is_ror_owner === false || (typeof f.tenure_factor === 'number' && f.tenure_factor < 1);
    if (leased) leasedDown += 1;
    else if (f.index_score != null) ownedScored += 1;
  }

  for (const r of reasonCodes || []) {
    const msg = String(r?.message || '');
    const code = String(r?.code || '');
    if (code === 'PORTFOLIO_SIZE' || /owned plot/i.test(msg)) {
      const m = msg.match(/(\d+)\s+owned/i);
      if (m) ownedScored = Number(m[1]);
    }
    if (code === 'TENURE_DISCOUNT' || /non-owned|leased/i.test(msg)) {
      const m = msg.match(/(\d+)\s+(?:non-owned|leased)/i);
      if (m) leasedDown = Number(m[1]);
    }
  }

  if (!total && (ownedScored || leasedDown)) {
    total = Math.max(ownedScored + leasedDown, list.length);
  }

  return { total, ownedScored, leasedDown };
}

function dataNotesFromView(opts: {
  reasonCodes: ReasonCode[];
  warnings?: string[];
  farms?: FarmAssessment[];
  nFailed?: number | null;
}): string[] {
  const notes: string[] = [];
  const skipCodes = new Set(['PORTFOLIO_SIZE', 'TENURE_DISCOUNT']);

  for (const r of opts.reasonCodes || []) {
    const code = String(r?.code || '');
    if (skipCodes.has(code)) continue;
    const msg = r?.message ? String(r.message) : code;
    if (msg) notes.push(msg);
  }

  for (const w of opts.warnings || []) {
    if (w) notes.push(String(w));
  }

  for (const f of opts.farms || []) {
    if (f.skipped_reason) {
      const id = f.farm_id || f.plot_key || 'plot';
      notes.push(`${id}: ${String(f.skipped_reason).replace(/^error:/, 'Error: ')}`);
    }
  }

  if (opts.nFailed && opts.nFailed > 0) {
    notes.push(`${opts.nFailed} plot(s) failed during scoring.`);
  }

  return Array.from(new Set(notes.map((n) => n.trim()).filter(Boolean)));
}

/**
 * No holding-level score — because no plot was scorable.
 *
 * "Insufficient data to score this farmer" on its own invites the reader to
 * assume the farmer is the problem. The breakdown says which of the three
 * things actually happened, and they have different consequences: land that
 * is not farmland is a permanent finding, land we could not see is a timing
 * one, and an error is ours.
 */
function NoHoldingScore({ farms }: { farms: FarmAssessment[] | undefined }) {
  const tally = { NOT_FARMLAND: 0, UNOBSERVED: 0, FAILED: 0 };
  for (const f of farms || []) {
    const s = terminalStateOfFarm(f).state;
    if (s === 'NOT_FARMLAND' || s === 'UNOBSERVED' || s === 'FAILED') tally[s] += 1;
  }
  const parts: string[] = [];
  if (tally.NOT_FARMLAND) parts.push(`${tally.NOT_FARMLAND} not farmland`);
  if (tally.UNOBSERVED) parts.push(`${tally.UNOBSERVED} not observable`);
  if (tally.FAILED) parts.push(`${tally.FAILED} failed`);

  return (
    <div
      className="mb-2 rounded-lg border px-3 py-2.5"
      style={{ background: '#FCF0D9', borderColor: '#F5E2B8' }}
    >
      <p className="text-[13px] font-semibold" style={{ color: '#7A5405' }}>
        No holding score — no plot could be scored.
      </p>
      {parts.length > 0 && (
        <p className="text-[12px] text-ink-2 mt-1 leading-snug">
          Of the plots on this holding: {parts.join(' · ')}. See the plot list for each.
        </p>
      )}
      <p className="text-[11px] text-ink-muted mt-1 leading-snug">
        This is not a low score. No number was produced.
      </p>
    </div>
  );
}

const PENALTY_LABELS: Record<string, string> = {
  parcel_marginal: 'Marginal parcel (small or irregular for 10 m imagery)',
  land_cover_flagged: 'Land cover doubtful (may not be cropland)',
  geometry_substituted: 'Boundary substituted (score measured around the plot, not on it)',
};

function penaltyLabel(k: string): string {
  return PENALTY_LABELS[k] ?? k.replace(/_/g, ' ');
}

/**
 * How data confidence turned the raw index into the score (WP4): raw index ×
 * confidence gate, and every discount the gate applied with its reason. Shown
 * for the whole holding, and per plot when plots were discounted.
 */
function ConfidenceGateRow({ view }: { view: ReturnType<typeof useRiskView> }) {
  const single = view.gatePenalties ?? null;
  const plots = (view.perFarm || [])
    .filter((f) => f.gate_penalties && Object.keys(f.gate_penalties.factors || {}).length > 0)
    .map((f) => ({ id: f.farm_id || f.plot_key || 'plot', gp: f.gate_penalties! }));
  const factors = Object.entries(single?.factors || {});
  if (view.gate == null && !factors.length && !plots.length) return null;
  const discounted = factors.length > 0 || plots.length > 0;

  return (
    <div className="mt-2 rounded-md border border-rule bg-paper/30 px-2.5 py-2 text-[11px] text-ink-2">
      <p className="font-semibold text-ink">
        Data confidence{view.gate != null ? ` ×${view.gate.toFixed(2)}` : ''}
        {view.rawIndex != null && view.score != null && (
          <span className="font-normal text-ink-2">
            {' '}· raw index {formatScoreOne(view.rawIndex)} × {view.gate?.toFixed(2) ?? '—'} = {formatScoreOne(view.score)} (0–100 index)
          </span>
        )}
      </p>
      {!discounted ? (
        <p className="mt-0.5 text-ink-muted">No discount for parcel size, land cover or boundary.</p>
      ) : (
        <ul className="mt-1 space-y-0.5">
          {factors.map(([k, v]) => (
            <li key={k}>• {penaltyLabel(k)} <span className="font-mono text-ink">×{v.toFixed(2)}</span></li>
          ))}
          {single && factors.length > 1 && (
            <li className="text-ink-muted">Combined ×{single.applied.toFixed(2)} (never below ×{single.floor.toFixed(2)})</li>
          )}
          {!factors.length && plots.map(({ id, gp }) => (
            <li key={id}>
              • {id}: {Object.entries(gp.factors).map(([k, v]) => `${penaltyLabel(k)} ×${v.toFixed(2)}`).join('; ')}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * Single KBS block beside Farmer Details (60% / 40%).
 * HARD RULE: only pass `data` when job SUCCESS.
 */
export function RiskScoreCard({
  data,
  placeholder,
  statusMessage,
}: {
  data: AssessmentPayload | null;
  placeholder?: boolean;
  statusMessage?: string;
}) {
  const showPlaceholder = placeholder || !data;
  const view = useRiskView(data);
  const insufficient = !!view.insufficientData || view.score == null;
  const kbs = showPlaceholder || insufficient ? null : toKbsScore(view.score);
  const band = kbsBandForScore(kbs);

  const weights = resolveWeights(view.weights);
  const pillarKeys = SUBSTANTIVE_SUBINDEX_KEYS.filter(
    (k) => view.subIndices[k] != null || weights[k] != null
  );

  const holding = plotHoldingStats(view.perFarm, view.nPlotsTotal, view.reasonCodes);
  const notes = showPlaceholder
    ? []
    : dataNotesFromView({
        reasonCodes: view.reasonCodes,
        warnings: view.warnings,
        farms: view.perFarm,
        nFailed: view.nPlotsFailed,
      });
  const riskSurface = bandCardSurface(band);

  return (
    <div className="bg-white rounded-xl border border-rule p-3.5 sm:p-4 h-full flex flex-col">
      <h2 className="text-[11px] font-semibold text-accent uppercase tracking-wider mb-0.5 bg-ok-bg/80 inline-block px-1.5 py-0.5 rounded">
        Krishi Bhoomi Score (KBS)
      </h2>
      <p className="text-[11px] text-ink-muted mb-2.5 leading-snug">
        Field-health index, scored 300–900. Reflects land and crop condition only — not a credit
        score, loan amount, or default probability.
      </p>

      {showPlaceholder ? (
        <div className="grid grid-cols-[70%_1fr] gap-2.5 items-stretch flex-1">
          <div className="opacity-70 min-w-0">
            <KbsGauge score={null} band={null} placeholder compact />
          </div>
          <div className="rounded-lg border border-rule bg-paper/60 p-3 flex flex-col justify-center">
            <p className="text-[10px] font-semibold text-ink-muted uppercase tracking-wider mb-1">
              Overall risk
            </p>
            <p className="text-xs text-ink-muted leading-snug">
              {statusMessage || 'Analyzing plots…'}
            </p>
          </div>
        </div>
      ) : (
        <>
          {insufficient && <NoHoldingScore farms={view.perFarm} />}

          {/* Row: gauge 70% + Overall Risk card 30% (card hugs content height) */}
          <div className="grid grid-cols-1 sm:grid-cols-[70%_1fr] gap-2.5 items-center">
            <div className="min-w-0">
              <KbsGauge score={kbs} band={band} compact />
            </div>
            <div
              className="relative overflow-hidden rounded-xl border-2 p-3.5 flex flex-col gap-2.5 self-center w-full"
              style={{
                background: riskSurface.background,
                borderColor: riskSurface.border,
              }}
            >
              <div
                className="absolute top-0 left-0 right-0 h-1"
                style={{ background: riskSurface.accent }}
                aria-hidden
              />
              <p
                className="text-[10px] font-bold uppercase tracking-wider"
                style={{ color: riskSurface.ink }}
              >
                Overall risk
              </p>
              {band ? (
                <>
                  <span
                    className="inline-flex self-start items-center px-2.5 py-1 rounded-full text-xs font-bold border shadow-sm"
                    style={bandChipStyle(band)}
                  >
                    {band.riskLabel} risk
                  </span>
                  {kbs != null && (
                    <div className="pt-0.5">
                      <p
                        className="text-2xl font-bold font-mono tabular-nums leading-none tracking-tight"
                        style={{ color: riskSurface.ink }}
                      >
                        {kbs}
                        <span className="text-sm font-semibold text-ink-muted ml-1">
                          / {KBS_MAX}
                        </span>
                      </p>
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted mt-1">
                        KBS · {band.name}
                      </p>
                    </div>
                  )}
                </>
              ) : (
                <p className="text-xs text-ink-muted">No band</p>
              )}
            </div>
          </div>

          {/* Full-width summary strip */}
          <div className="mt-2.5 rounded-lg border border-rule bg-paper/40 px-3 py-2.5 space-y-1">
            {band ? (
              <p className="text-xs text-ink leading-snug">
                Score sits in the <span className="font-semibold">{band.name}</span> band —{' '}
                {band.shortDescription}
              </p>
            ) : (
              <p className="text-xs text-ink-muted">No KBS band available for this run.</p>
            )}
            {holding.total > 0 && (
              <p className="text-[11px] text-ink-2">
                {holding.total} plots on holding · {holding.ownedScored} owned scored ·{' '}
                {holding.leasedDown} down-weighted
              </p>
            )}
          </div>

          {/* Compact pillar cards */}
          {pillarKeys.length > 0 && (
            <div className="mt-2.5 grid grid-cols-2 lg:grid-cols-4 gap-1.5">
              {pillarKeys.map((k) => {
                const v = view.subIndices[k] ?? 0;
                const w = weights[k];
                const pct = Math.max(0, Math.min(100, v));
                const bar = scoreColor(pct);
                return (
                  <div
                    key={k}
                    className="rounded-md border border-rule bg-paper/40 px-2 py-1.5 space-y-1"
                    title={subIndexSource(k)}
                  >
                    <div className="flex items-start justify-between gap-1">
                      <div className="flex items-center gap-1 min-w-0">
                        <PillarIcon kind={k} />
                        <span className="text-[10px] font-semibold text-ink leading-tight line-clamp-2">
                          {subIndexLabel(k)}
                        </span>
                      </div>
                      <span className="text-xs font-bold font-mono text-ink tabular-nums shrink-0">
                        {formatScoreOne(v)}
                      </span>
                    </div>
                    <div className="h-1 bg-rule-strong rounded-full overflow-hidden">
                      <div
                        className="h-full rounded-full"
                        style={{ width: `${pct}%`, background: bar }}
                      />
                    </div>
                    {w != null && (
                      <p className="text-[10px] text-ink-muted leading-none">
                        weight {formatScoreOne(w)}%
                      </p>
                    )}
                    {subIndexSource(k) && (
                      <p className="text-[9.5px] text-ink-muted leading-snug line-clamp-2">{subIndexSource(k)}</p>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <ConfidenceGateRow view={view} />
          {view.score != null && (
            <p className="mt-1.5 text-[10.5px] text-ink-muted">
              Vigour method: {cviMethodLabel(cviVersionOfPayload(data))}
            </p>
          )}

          {notes.length > 0 && (
            <details className="mt-2 rounded-md border border-rule bg-paper/30 px-2.5 py-1.5">
              <summary className="cursor-pointer text-[11px] font-semibold text-ink-2 select-none">
                Data notes ({notes.length})
              </summary>
              <ul className="mt-1.5 space-y-1 pb-0.5">
                {notes.map((n, i) => (
                  <li key={i} className="text-[11px] text-ink-2 leading-snug">
                    • {n}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}
