/** Farm Monitoring shapes, as the gateway returns them (backend/farm_monitoring/api.py). */

import type { VillageCondition } from '../../components/village/VillageNormalChart';
import type { DroughtPanelData } from '../../components/village/DroughtPanel';
import type { SowingEvidenceData } from '../../components/sowing/SowingEvidence';
import type { YieldEstimate } from '../../components/yield/YieldEstimators';

export type { VillageCondition };

export interface ParcelView {
  parcel_id: string;
  external_ref?: string | null;
  /** Readable farm name, unique per client: state code + number, e.g. "TG_Farm_001". */
  farm_code?: string | null;
  /** The farmer's name, when given; editable on the farm page. */
  farmer_name?: string | null;
  status: 'active' | 'pending_boundary' | 'rejected' | 'retired' | string;
  boundary_confirmed: boolean;
  source: string;
  pixel_class?: 'village_context' | 'field_scalar' | 'field_map' | null;
  geometry: GeoJSON.Geometry;
  area_ha?: number | null;
  lgd?: { state?: string; district?: string; taluka?: string; village?: string };
  verdicts?: Record<string, { outcome?: string; reason?: string; note?: string } | undefined>;
  declared_crop?: string | null;
  declared_sowing?: string | null;
  declared_harvest?: string | null;
  sowing_type?: SowingType | null;
  created_at?: string | null;
  /** Present when the list is fetched with `summary=true`. */
  summary?: ParcelSummary | null;
}

/** Per-farm line for the farm list: latest stored state and risk-window counts (no imagery). */
export interface ParcelSummary {
  monitored: boolean;
  risk_windows_open: number;
  risk_windows_upcoming: number;
  risk_windows_season: number;
  as_of?: string;
  /** The crop season the pipeline monitored this farm in, and its starting year. */
  season?: string | null;
  season_year?: number | null;
  stage?: string | null;
  das?: number | null;
  crop_observed?: string | null;
  /** Latest scored look; null for village-context farms or when nothing could be compared. */
  health?: 'healthy' | 'mild' | 'moderate' | 'severe' | null;
  health_date?: string | null;
  village_context?: boolean;
  last_clear_observation?: string | null;
  harvest_start?: string | null;
  harvest_end?: string | null;
  next_pick?: { pick: number; expected: string; status: string } | null;
  /** Boundary check (S18) of the latest run. */
  boundary?: { status?: string | null; review_stage?: string | null } | null;
}

export type SowingType = 'direct_sowing' | 'transplanting' | 'ratoon';

export const SOWING_TYPE_LABELS: Record<SowingType, string> = {
  direct_sowing: 'Direct sowing',
  transplanting: 'Transplanting',
  ratoon: 'Ratoon',
};

/** What the declared date means for each sowing type. */
export const SOWING_DATE_LABELS: Record<SowingType, string> = {
  direct_sowing: 'Sowing date',
  transplanting: 'Transplanting date',
  ratoon: 'Ratoon start date',
};

export interface CropOption {
  name: string;
  aliases: string[];
}

export interface RunStatus {
  run_id: string;
  status: 'queued' | 'running' | 'done' | 'failed';
  as_of: string;
  parcels: string[];
  message?: string;
  started_at?: string;
  finished_at?: string | null;
  report?: { parcels: Array<{ parcel_id: string; skipped?: string | null; rasters?: number; stage?: string | null }> };
}

export interface StressLook {
  date: string;
  das?: number | null;
  class?: string | null;
  type?: string | null;
  z?: { ndvi?: number | null; ndre?: number | null; ndmi?: number | null } | null;
  stressed_fraction?: number | null;
  confirmed?: boolean;
  reference?: string | null;
}

export interface WeatherDay {
  date: string;
  rain_mm?: number | null;
  tmax?: number | null;
  tmin?: number | null;
  et0?: number | null;
  vpd?: number | null;
  soil_water?: number | null;
}

export interface ParcelWeather {
  source?: string | null;
  days?: WeatherDay[];
  forecast?: WeatherDay[];
  totals?: { rain_mm?: number | null; rainy_days?: number; tmax_mean?: number | null; tmin_mean?: number | null; hottest?: number | null };
}

export interface ParcelRaster {
  raster_id: string;
  parcel_id: string;
  product: string;
  observed_on?: string | null;
  season?: string | null;
  year?: number | null;
  sensor?: string | null;
  crop?: string | null;
  stage?: string | null;
  blob_store: string;
  size_bytes: number;
  download_url?: string | null;
  clear_fraction?: number | null;
  bounds?: [[number, number], [number, number]] | null;
  meta?: {
    legend?: { vmin: number; vmax: number; ramp: string[]; units?: string } | Array<{ value: number; label: string; color: string }> | null;
    stats?: { mean?: number; p10?: number; p90?: number; valid_pixels?: number; class_share?: Record<string, number> };
    note?: string;
  };
}

export interface ParcelState {
  state_id: string;
  as_of: string;
  season: string;
  year: number;
  run_id: string;
  crop_declared?: string | null;
  crop_observed?: string | null;
  sowing_p10?: string | null;
  sowing_p50?: string | null;
  sowing_p90?: string | null;
  stage?: string | null;
  stress_class?: string | null;
  harvest_start?: string | null;
  harvest_end?: string | null;
  picks?: Array<{ pick: number; expected: string; status: 'done' | 'due' | 'upcoming' }>;
  low_resolution?: boolean;
  pixel_class?: string | null;
  das?: number | null;
  last_clear_observation?: string | null;
  looks?: StressLook[];
  weather?: ParcelWeather;
  sowing_model?: SowingModel;
  /** Anchored / reference index, the radiation-use line (S7) and their median when both give t/ha. */
  yield_estimate?: YieldEstimate;
  knowledge?: KnowledgeProvenance;
  /** Thermal time (S6): growing degree days since sowing, base temperature, stage clock (das / gdd). */
  phenology_clock?: { clock?: 'das' | 'gdd' | string; base_temp_c?: number | null; gdd_since_sowing?: number | null; sowing?: string | null };
  /** Boundary check (S18) of this run: status, review stage, pixels used. */
  boundary?: { check_id?: string; status?: string; review_stage?: string; effective_pixels?: number; inside_pixels?: number; boundary_version?: number };
  /** Water adequacy (S14) from the village water balance: WRSI since sowing, MAI last 4 weeks, soil capacity used. */
  water?: { awc_mm?: number | null; kc?: number | null; awc_scope?: string | null; awc_source?: string | null; wrsi_pct?: number | null; mai_4w_pct?: number | null };
  created_at?: string;
}

export interface ParcelAlert {
  alert_id: string;
  type: string;
  severity: string;
  starts: string;
  expires: string;
  agent?: string | null;
  stage?: string | null;
  evidence?: Record<string, unknown>;
  note?: string;
  rule_id?: string | null;
  /** When the alert.created webhook reached every subscription (WP8). */
  delivered_at?: string | null;
}

/** GET villages/baseline (WP6): the village's season context from the latest monitoring run. */
export interface VillageBaseline {
  baseline_id?: string;
  village_key: string;
  lgd?: { state?: string | null; district?: string | null; taluka?: string | null; village?: string | null; village_code?: string | null };
  as_of: string;
  season: string;
  year: number;
  run_id?: string;
  /** Monitored farms the caller may see (D-2); null when the cohort is withheld. */
  parcel_count: number | null;
  /** D-2: whose farms the cohort covers: all (Super Admin), yours (your organisation or your own farms), withheld. */
  cohort_scope?: 'all' | 'yours' | 'withheld';
  cohort_note?: string;
  village_condition?: VillageCondition | null;
  onset?: { date?: string | null; cumulative_mm?: number | null; false_starts?: Array<string | null>; note?: string | null } | null;
  /** Per crop: monitored parcels, their sowing spread, stages, stress and record status. */
  cohort?: Record<string, {
    n: number;
    sowing?: { p10?: string | null; p50?: string | null; p90?: string | null } | null;
    stages?: Record<string, number>;
    stress?: Record<string, number>;
    status?: Record<string, number>;
  }>;
  risk_summary?: Record<string, unknown>;
  knowledge?: KnowledgeProvenance;
  /** Drought panel (S3 + S13): separate indicators, each with its own status. */
  drought?: DroughtPanelData;
  created_at?: string;
}

/** What the run knew (raster engine `EngineKnowledge.provenance`): the level that answered, per crop. */
export interface KnowledgeProvenance {
  zone_id?: string | null;
  matched_by?: string | null;
  state?: string | null;
  season?: string | null;
  crops?: Record<string, {
    readiness?: string;
    readiness_reason?: string;
    season?: string;
    pack_version?: string;
    scopes?: string[];
    /** DAS span whose canopy most decides yield, and the pack that set it (or generic_default). */
    yield_window?: { das: [number, number]; source: string };
    stage_clock?: string;
    base_temp_c?: number | null;
  }>;
  onset_rule?: { source?: string; anchors_sowing?: boolean; [k: string]: unknown };
  /** Village soil-water bucket parameters (place knowledge, site/water_balance.yaml). */
  water_balance?: { awc_mm?: number; kc?: number; source?: string; status?: string; scope?: string; note?: string };
}

export interface StorageStatus {
  records: string;
  rasters: string;
  bucket?: string | null;
  supabase_database: boolean;
  supabase_storage: boolean;
}

export const STATUS_LABELS: Record<string, string> = {
  active: 'Active',
  pending_boundary: 'Boundary to confirm',
  rejected: 'Rejected',
  retired: 'Retired',
};

export const STATUS_STYLES: Record<string, string> = {
  active: 'bg-ok-bg text-ok',
  pending_boundary: 'bg-info-bg text-info',
  rejected: 'bg-bad-bg text-bad',
  retired: 'bg-rule-soft text-ink-2',
};

export const PIXEL_CLASS_LABELS: Record<string, string> = {
  village_context: 'Village context only',
  field_scalar: 'Field score',
  field_map: 'Field score + intra-field map',
};

export function verdictLine(v: { outcome?: string; reason?: string; note?: string } | undefined | null): string {
  if (!v) return '—';
  return [v.outcome, v.reason || v.note].filter(Boolean).join(' · ') || '—';
}

/** Registered parcels as a map layer (field_id = parcel_id so clicks resolve). */
export function parcelsToFeatures(parcels: ParcelView[], selected: string | null): GeoJSON.FeatureCollection {
  return {
    type: 'FeatureCollection',
    features: parcels
      .filter((p) => p.geometry && p.geometry.type !== 'Point')
      .map((p) => ({
        type: 'Feature' as const,
        geometry: p.geometry,
        properties: {
          field_id: p.parcel_id,
          crop: p.declared_crop || p.status,
          status: p.status,
          selected: p.parcel_id === selected,
        },
      })),
  };
}

/** Index colour template (docs/Index_Colour_Templates_Sowing_to_Harvest.docx): six stepped classes. */
export interface RasterLegend {
  name: string;
  kind: 'ramp' | 'classes';
  units?: string;
  no_data: string;
  classes: Array<{ min?: number | null; max?: number | null; value?: number; color: string; label: string; meaning: string }>;
}

export interface ValueGrid {
  product: string;
  width: number;
  height: number;
  bounds_3857: [number, number, number, number]; // left, bottom, right, top
  values: Array<number | null>;
}

export interface SowingModel {
  used?: boolean;
  date?: string;
  stretch?: number;
  shift_days?: number;
  season_days?: number;
  rmse?: number;
  rise_seen?: number;
  note?: string;
  reason?: string;
  /** The farmer's declared date checked against the canopy (state_updater.declared_sowing_check). */
  declared_check?: { status: 'consistent' | 'corrected' | string; declared: string; observed: string; days?: number; note?: string };
  transplanted_on?: string;
  nursery_days?: number;
  /** S9: rain onset, the satellite cues with their implied dates, satellite-only estimate, radar looks per track. */
  evidence?: SowingEvidenceData;
}

/** One archived image of the farm (GET parcels/<id>/dashboard → frames). */
export interface Frame {
  raster_id: string;
  product: string;
  observed_on: string;
  bounds?: [[number, number], [number, number]] | null;
  stats: { mean?: number; p10?: number; p90?: number; valid_pixels?: number; class_share?: Record<string, number> };
  stage?: string | null;
  sensor?: string | null;
  clear_fraction?: number | null;
  /** Cloud gaps on this farm were filled (field level + spatial pattern); display only. */
  imputed?: boolean;
  quality?: { kind: 'partial' | 'heavy' | 'invalid_optical' | string; confidence: number } | null;
}

/** How a cloud-filled image was made, in plain words. */
export const GAP_FILL_LABELS: Record<string, string> = {
  partial: 'cloudy patches filled',
  heavy: 'mostly cloudy, re-estimated',
  invalid_optical: 'unreliable image, re-estimated',
};

export interface WeatherEvent {
  type: 'heavy_rain' | 'heat' | 'dry_spell' | string;
  severity: 'moderate' | 'high' | string;
  start: string;
  end: string;
  value: number;
  unit: string;
  label: string;
}

/** GET parcels/<id>/dashboard: the farm page in one call (no pixels). */
export interface FarmDashboard {
  farm: ParcelView;
  state: ParcelState | null;
  history: ParcelState[];
  alerts: ParcelAlert[];
  weather: ParcelWeather & { events?: WeatherEvent[] };
  frames: Frame[];
  legends: Record<string, RasterLegend>;
  /** The crop's expected stage calendar (backend stage_schedule.py); null on older backends. */
  stage_schedule?: Array<{ stage: string; start: string; end: string }> | null;
  village: { as_of?: string; parcel_count?: number; village_condition?: VillageCondition | null; onset?: { date?: string | null } | null; drought?: DroughtPanelData } | null;
}
