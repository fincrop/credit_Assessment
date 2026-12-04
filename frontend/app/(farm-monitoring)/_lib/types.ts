/** Farm Monitoring shapes, as the gateway returns them (backend/farm_monitoring/api.py). */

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
  yield_estimate?: {
    basis?: string; yield_index?: number | null; index_p10?: number; index_p90?: number;
    yield_t_ha?: number | null; yield_p10?: number; yield_p90?: number; observed_window_share?: number;
    label?: string; note?: string;
  };
  knowledge?: Record<string, unknown>;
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
}

export interface VillageBaseline {
  village_key: string;
  as_of: string;
  season: string;
  year: number;
  parcel_count: number;
  village_condition?: { status?: string; note?: string } | null;
  onset?: { date?: string | null } | null;
  cohort?: Record<string, { n: number; sowing?: { p50?: string | null } }>;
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
  village: { as_of?: string; parcel_count?: number; village_condition?: { status?: string } | null; onset?: { date?: string | null } | null } | null;
}
