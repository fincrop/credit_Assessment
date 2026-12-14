/** ESG & Carbon: types and gateway calls through the console proxy (/api/esg/<path>). */

export type Risk = 'low' | 'review' | 'high' | 'unknown';

export interface FrameworkInfo {
  framework: string;
  name: string;
  short?: string;
  version?: string;
  status?: string;
  cutoff_date?: string | null;
  commodities: string[];
  note?: string | null;
  requirements: number;
  checks: string[];
}

export type BoundarySource = 'drawn' | 'uploaded' | 'farms';
/** The project's own area, WGS84 longitude/latitude. */
export type ProjectBoundary = GeoJSON.Polygon | GeoJSON.MultiPolygon;

export interface EsgProjectSummary {
  project_id: string;
  name: string;
  frameworks: string[];
  parcel_ids: string[];
  boundary?: ProjectBoundary | null;
  boundary_source?: BoundarySource | null;
  boundary_area_ha?: number | null;
  commodity?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  status: 'active' | 'archived';
  notes?: string | null;
  org_id?: string | null;
  created_by?: string | null;
  created_at: string;
  plots: number;
  plots_by_risk: Partial<Record<Risk, number>>;
  evidence_items: number;
  last_evidence_at?: string | null;
}

export interface RequirementRow {
  id: string;
  ref?: string;
  title: string;
  text?: string;
  rs: 'yes' | 'partly' | 'no';
  check?: string | null;
  evidence_types: string[];
  field_task?: string | null;
  state: string;
  parcels_covered: number | null;
  parcels_total: number;
  risk_counts: Partial<Record<Risk, number>>;
  attached: number;
  team: { status?: string; note?: string | null; by?: string | null; at?: string };
}

export interface CheckCell {
  evidence_id: string;
  verdict: string | null;
  risk: Risk | null;
  summary?: string | null;
  status: string;
  created_at: string;
}

export interface PlotRow {
  parcel_id: string;
  name: string;
  area_ha?: number | null;
  crop?: string | null;
  lgd: { state?: string; district?: string; taluka?: string; village?: string };
  geometry?: GeoJSON.Geometry | null;
  risk: Risk | null;
  checks: Record<string, CheckCell>;
  /** S18: the plot's latest boundary check (a wrong boundary weakens every check on it). */
  boundary?: { status: string; review_stage?: string; as_of?: string; decision?: string | null; boundary_version?: number } | null;
}

export interface ProjectDetail extends EsgProjectSummary {
  requirement_status: Record<string, { status?: string; note?: string | null; by?: string | null; at?: string }>;
  by_framework: Record<string, { requirements: RequirementRow[]; plots: PlotRow[] }>;
  hidden_plots: number;
  /** Project farms whose centre lies outside the project boundary. */
  plots_outside_boundary?: string[];
}

export interface EvidenceItem {
  evidence_id: string;
  project_id: string;
  parcel_id?: string | null;
  framework: string;
  check?: string | null;
  requirement_ids: string[];
  kind: string;
  title: string;
  verdict?: string | null;
  result: Record<string, unknown> & { summary?: string; risk?: Risk; note?: string | null; reference?: string | null };
  provenance: Record<string, unknown> & {
    datasets?: Array<{ id?: string; name?: string; resolution_m?: number; role?: string; reference_date?: string }>;
    source?: string;
    method?: string;
    run_at?: string;
  };
  limitation?: string | null;
  status: string;
  created_by?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_note?: string | null;
  created_at: string;
}

export interface CheckRun {
  run_id: string;
  status: 'queued' | 'running' | 'done' | 'failed';
  message?: string;
  plots?: number;
  evidence?: number;
}

export async function esgApi<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/esg/${path}`, {
    credentials: 'include',
    ...init,
    headers: init?.body ? { 'Content-Type': 'application/json', ...(init.headers || {}) } : init?.headers,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (body as { detail?: unknown; error?: unknown }).detail ?? (body as { error?: unknown }).error;
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail) ? 'Check the form fields' : `HTTP ${res.status}`);
  }
  return body as T;
}

export const RISK_STYLE: Record<Risk | 'none', { label: string; color: string; bg: string; ink: string }> = {
  low: { label: 'Low risk', color: '#2E8B57', bg: 'bg-ok-bg', ink: 'text-ok' },
  review: { label: 'Needs review', color: '#D9B23A', bg: 'bg-warn-bg', ink: 'text-warn' },
  high: { label: 'High risk', color: '#C2410C', bg: 'bg-bad-bg', ink: 'text-bad' },
  unknown: { label: 'Not assessed', color: '#8C98A4', bg: 'bg-rule-soft', ink: 'text-ink-2' },
  none: { label: 'Not checked', color: '#A9B5AF', bg: 'bg-rule-soft', ink: 'text-ink-muted' },
};

/** Plain-language verdicts. */
export const VERDICT_LABELS: Record<string, string> = {
  no_forest_at_cutoff: 'No forest at cut-off',
  forest_at_cutoff: 'Forest at cut-off',
  deforestation_signal: 'Loss of forest after cut-off',
  tree_loss_after_cutoff: 'Tree loss after cut-off',
  not_assessed: 'Not assessed',
  complete: 'Complete',
  needs_polygon: 'Needs a boundary',
  missing: 'Missing',
  declared: 'Declared',
  partial: 'Partly recorded',
  no_clearing: 'No clearing in look-back',
  forest_in_lookback: 'Forest in look-back',
  clearing_in_lookback: 'Clearing in look-back',
  census_eligible: 'Census-based eligible',
  area_based_only: 'Area-based only',
  rice_detected: 'Rice seasons detected',
  no_rice_signal: 'No rice signal',
  si_series_ready: 'Stocking index ready',
  si_series_partial: 'Stocking index partial',
  benchmark_computed: 'Benchmark computed',
  match_not_valid: 'Control match failed',
  matched_awaiting_years: 'Matched, awaiting years',
  burning_detected: 'Burning detected',
  possible_burning: 'Possible burning',
  no_burning_seen: 'No burning seen',
  no_crop_seen: 'No crop seen',
  exposure_low: 'Low exposure',
  exposure_medium: 'Medium exposure',
  exposure_high: 'High exposure',
  portfolio_summarised: 'Summarised',
};

export const CHECK_LABELS: Record<string, string> = {
  geolocation: 'Plot location',
  deforestation_free: 'Deforestation-free',
  production_period: 'Production period',
  land_history: 'Land-use history',
  woody_eligibility: 'Woody cover',
  rice_water_regime: 'Rice & flooding (radar)',
  stocking_index: 'Stocking index',
  performance_benchmark: 'Performance benchmark',
  residue_burning: 'Residue burning',
  climate_exposure: 'Climate exposure',
  climate_portfolio: 'Portfolio exposure',
};

export const STATE_LABELS: Record<string, { label: string; tone: 'ok' | 'warn' | 'bad' | 'neutral' | 'info' }> = {
  evidence_ready: { label: 'Evidence ready', tone: 'ok' },
  accepted_by_team: { label: 'Accepted by team', tone: 'ok' },
  evidence_attached: { label: 'Evidence attached', tone: 'info' },
  review: { label: 'Needs review', tone: 'warn' },
  partial: { label: 'Some plots missing', tone: 'warn' },
  attention: { label: 'Needs attention', tone: 'bad' },
  not_run: { label: 'Checks not run', tone: 'neutral' },
  open: { label: 'Open', tone: 'neutral' },
};

export const EVIDENCE_STATUS_LABELS: Record<string, string> = {
  not_assessed: 'Not assessed',
  missing: 'Missing',
  available_unreviewed: 'Not reviewed yet',
  quality_checked: 'Quality checked',
  sufficient_internal: 'Sufficient (internal)',
  insufficient: 'Insufficient',
  requires_field: 'Needs field check',
  requires_specialist: 'Needs specialist',
  accepted_by_team: 'Accepted by team',
  submitted: 'Submitted for review',
  external_accepted: 'Accepted by external reviewer',
  external_rejected: 'Rejected by external reviewer',
};
