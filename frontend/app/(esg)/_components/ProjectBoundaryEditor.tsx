'use client';

/**
 * The project's own area: the programme or estate outline that carbon accounting,
 * leakage belts and EUDR area statements use. Draw it on the map, upload it
 * (GeoJSON, KML, KMZ or a zipped shapefile), or take the union of the project's
 * farms. The project's farms are drawn read-only underneath, and farms outside the
 * outline are listed.
 *
 * Reuses the classification page's map and upload (Leaflet + Geoman).
 */

import { useEffect, useMemo, useState } from 'react';
import { AoiMap } from '../../(classification-monitoring)/classification/components/AoiMap';
import { AoiUpload } from '../../(classification-monitoring)/classification/components/AoiUpload';
import {
  formatHa,
  geometryAreaHa,
  geometryCentroid,
  type AreaOfInterest,
} from '../../(classification-monitoring)/classification/types';
import type { BoundarySource, ProjectBoundary } from '../_lib/esg';

const BTN = 'inline-flex h-9 items-center justify-center rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink hover:border-ink-muted disabled:opacity-50';

interface FarmGeo {
  parcel_id: string;
  farm_code?: string | null;
  external_ref?: string | null;
  geometry?: GeoJSON.Geometry | null;
}

const SOURCE_LABEL: Record<BoundarySource, string> = {
  drawn: 'Drawn on the map',
  uploaded: 'Uploaded file',
  farms: "Union of the project's farms",
};

export function toAreas(boundary: ProjectBoundary | null, source: BoundarySource | null): AreaOfInterest[] {
  if (!boundary) return [];
  const polys: GeoJSON.Polygon[] =
    boundary.type === 'Polygon'
      ? [boundary]
      : boundary.coordinates.map((coordinates) => ({ type: 'Polygon', coordinates }));
  return polys.map((g, i) => ({
    aoi_id: `project-${i}`,
    name: polys.length > 1 ? `Project area ${i + 1}` : 'Project area',
    source: source === 'uploaded' ? 'uploaded' : 'drawn',
    boundary: g,
    area_ha: geometryAreaHa(g),
    centroid: geometryCentroid(g),
  }));
}

function fromAreas(areas: AreaOfInterest[]): ProjectBoundary | null {
  const polys: GeoJSON.Position[][][] = [];
  for (const a of areas) {
    if (a.boundary.type === 'Polygon') polys.push(a.boundary.coordinates);
    else polys.push(...a.boundary.coordinates);
  }
  if (!polys.length) return null;
  return polys.length === 1 ? { type: 'Polygon', coordinates: polys[0] } : { type: 'MultiPolygon', coordinates: polys };
}

export function ProjectBoundaryEditor({
  farmIds,
  boundary,
  source,
  onChange,
  onUseFarms,
  outsideIds,
  busy = false,
  readOnly = false,
}: {
  /** The project's farms, drawn underneath (and used for "union of farms"). */
  farmIds: string[];
  boundary: ProjectBoundary | null;
  source: BoundarySource | null;
  /** A new outline (drawn, uploaded, or the farms' union), or null to remove it. */
  onChange: (boundary: ProjectBoundary | null, source: BoundarySource | null) => void;
  /** Server-side union of the saved project's farms; without it the union is built here. */
  onUseFarms?: () => void;
  /** Farms whose centre lies outside the saved outline. */
  outsideIds?: string[];
  busy?: boolean;
  readOnly?: boolean;
}) {
  const [farms, setFarms] = useState<FarmGeo[]>([]);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    let live = true;
    fetch('/api/farm-monitoring/parcels?limit=1000', { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : { parcels: [] }))
      .then((b: { parcels?: FarmGeo[] }) => { if (live) setFarms(b.parcels ?? []); })
      .catch(() => { if (live) setFarms([]); });
    return () => { live = false; };
  }, []);

  const chosen = useMemo(() => {
    const ids = new Set(farmIds);
    return farms.filter((f) => ids.has(f.parcel_id) && f.geometry);
  }, [farms, farmIds]);
  const outside = useMemo(() => new Set(outsideIds ?? []), [outsideIds]);

  const farmLayer = useMemo<GeoJSON.FeatureCollection>(() => ({
    type: 'FeatureCollection',
    features: chosen.map((f) => ({
      type: 'Feature',
      geometry: f.geometry as GeoJSON.Geometry,
      properties: {
        field_id: f.parcel_id,
        name: f.farm_code || f.external_ref || f.parcel_id,
        label: outside.has(f.parcel_id) ? 'Outside the project area' : 'Project farm',
      },
    })),
  }), [chosen, outside]);

  const areas = useMemo(() => toAreas(boundary, source), [boundary, source]);
  const totalHa = areas.reduce((s, a) => s + a.area_ha, 0);
  const locked = readOnly || (!editing && !!boundary && !!onUseFarms);

  const setAreas = (next: AreaOfInterest[]) => {
    const uploaded = next.some((a) => a.source === 'uploaded');
    onChange(fromAreas(next), next.length ? (uploaded ? 'uploaded' : 'drawn') : null);
  };

  const unionHere = () => {
    const polys = chosen.flatMap((f) => {
      const g = f.geometry as GeoJSON.Geometry;
      if (g.type === 'Polygon') return [g.coordinates];
      if (g.type === 'MultiPolygon') return g.coordinates;
      return [];
    });
    if (polys.length) onChange({ type: 'MultiPolygon', coordinates: polys }, 'farms');
  };

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[13px] text-ink-2">
          {boundary
            ? <>Project area <b className="text-ink">{formatHa(totalHa)}</b> · {source ? SOURCE_LABEL[source] : 'Outline'}</>
            : 'No project area yet. Draw it with the map tools, upload a file, or use the farms.'}
          {outside.size > 0 && (
            <span className="ml-2 rounded-full bg-warn-bg px-2 py-0.5 text-[12px] font-medium text-warn">
              {outside.size} farm{outside.size === 1 ? '' : 's'} outside the area
            </span>
          )}
        </p>
        {!readOnly && (
          <div className="flex flex-wrap gap-2">
            {locked ? (
              <button type="button" className={BTN} onClick={() => setEditing(true)}>Edit area</button>
            ) : (
              <>
                <button type="button" className={BTN} disabled={busy || !chosen.length}
                        onClick={() => (onUseFarms ? onUseFarms() : unionHere())}
                        title={chosen.length ? "Outline = the union of the project's farm boundaries" : 'Choose farms with a drawn boundary first'}>
                  Use the farms&apos; outline
                </button>
                {boundary && (
                  <button type="button" className={`${BTN} text-bad`} disabled={busy} onClick={() => onChange(null, null)}>
                    Remove area
                  </button>
                )}
                {onUseFarms && <button type="button" className={BTN} onClick={() => setEditing(false)}>Done</button>}
              </>
            )}
          </div>
        )}
      </div>

      <div className="overflow-hidden rounded-[12px] border border-rule">
        <AoiMap
          areas={areas}
          onAreasChange={setAreas}
          resultLayer={farmLayer.features.length ? farmLayer : null}
          readOnly={locked}
          heightClass="h-[380px]"
          fitToResult={!boundary}
        />
      </div>

      {!locked && <AoiUpload areas={areas} onAreasChange={setAreas} disabled={busy} />}
      <p className="text-[12px] text-ink-muted">
        The outline is the area the project accounts for. Farms are shown in green underneath; a farm whose centre is
        outside the outline is flagged. Coordinates are stored as WGS84 longitude/latitude.
      </p>
    </div>
  );
}
