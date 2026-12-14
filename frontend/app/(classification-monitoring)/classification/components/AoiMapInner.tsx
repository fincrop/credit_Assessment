'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import '@geoman-io/leaflet-geoman-free';
import '@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.css';
import type { AreaOfInterest, ClassStat } from '../types';
import { geometryAreaHa, geometryCentroid, formatHa, NON_CROP_COLORS, classColor } from '../types';
import { AOI_COLORS } from '../lib/parseAoi';
import { MAP_COLORS } from '../../../lib/mapStyle';
import { parseLatLng } from '../../../lib/coords';

/** Zoom for a pasted point: close enough to see and draw a 1-2 acre field. */
const SEARCH_ZOOM = 17;

interface Props {
  areas: AreaOfInterest[];
  onAreasChange: (areas: AreaOfInterest[]) => void;
  /** Result overlay — drawn read-only beneath the AOI outlines. */
  resultLayer?: GeoJSON.FeatureCollection | null;
  /** Called with (feature) when a classified field is clicked. */
  onFieldClick?: (props: Record<string, unknown>) => void;
  /** Hide draw controls once the job is running. */
  readOnly?: boolean;
  heightClass?: string;
  /** Crop legend (colour + area) drawn over the map. */
  legend?: ClassStat[] | null;
  /** Overlay in the map's top-right, e.g. the download menu. */
  toolbar?: ReactNode;
  /**
   * Pre-rendered raster product (PNG already in Web Mercator) drawn in its own
   * pane below the field outlines. While one is shown, fields draw as outlines.
   */
  rasterOverlay?: RasterOverlaySpec | null;
  /** Panel in the map's bottom-right, e.g. the raster product picker and legend. */
  overlay?: ReactNode;
  /** Field drawn with a heavier outline (matched on `properties.field_id`). */
  selectedFieldId?: string | null;
  /** Zoom to the result layer whenever it changes (when no area of interest is drawn). */
  fitToResult?: boolean;
  /** Pointer position over the map (lat/lng and the point inside the map box); null on leave. */
  onHover?: (p: MapHover | null) => void;
  /**
   * Bounds to zoom to instead of the whole result layer, e.g. where most farms
   * are. [[south, west], [north, east]]. The map re-fits when this changes.
   */
  focusBounds?: [[number, number], [number, number]] | null;
  /** Draw a pin at each result feature's centre while zoomed out, so small farms stay findable. */
  pins?: boolean;
}

export interface MapHover {
  lat: number;
  lng: number;
  x: number;
  y: number;
}

export interface RasterOverlaySpec {
  url: string;
  /** [[south, west], [north, east]] in lat/lon. */
  bounds: [[number, number], [number, number]];
  opacity: number;
}

const ESRI_IMAGERY =
  'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
const ESRI_LABELS =
  'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}';
const OSM_STREETS = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';

/**
 * Resize a map only while it is still the mounted one. A delayed resize after the map
 * was removed (3D view, page change) reads a pane that no longer exists ("_leaflet_pos").
 */
function resizeIfLive(map: L.Map | null, current: L.Map | null): void {
  if (!map || map !== current) return;
  const panes = (map as unknown as { _mapPane?: HTMLElement })._mapPane;
  if (!panes || !map.getContainer().isConnected) return;
  map.invalidateSize({ animate: false });
}

function isNamedCrop(crop: string): boolean {
  return !(crop in NON_CROP_COLORS);
}

export default function AoiMapInner({
  areas,
  onAreasChange,
  resultLayer,
  onFieldClick,
  readOnly = false,
  heightClass = 'h-[520px]',
  legend = null,
  toolbar,
  rasterOverlay = null,
  overlay,
  selectedFieldId = null,
  fitToResult = false,
  onHover,
  focusBounds = null,
  pins = false,
}: Props) {
  const shellRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const aoiGroupRef = useRef<L.FeatureGroup | null>(null);
  const resultGroupRef = useRef<L.FeatureGroup | null>(null);

  // Refs mirror props so the Leaflet callbacks registered once on mount always
  // read current values without re-registering (which would drop the map).
  // Synced in a layout effect, which runs before every passive effect below.
  const areasRef = useRef(areas);
  const onAreasChangeRef = useRef(onAreasChange);
  const onFieldClickRef = useRef(onFieldClick);
  const onHoverRef = useRef(onHover);
  const resultLayerRef = useRef(resultLayer);
  const selectedFieldIdRef = useRef(selectedFieldId);
  const outlineOnlyRef = useRef(Boolean(rasterOverlay));
  const resultGeoJsonRef = useRef<L.GeoJSON | null>(null);
  const pinGroupRef = useRef<L.FeatureGroup | null>(null);
  const pinsRef = useRef(pins);
  const focusBoundsRef = useRef(focusBounds);
  useLayoutEffect(() => {
    areasRef.current = areas;
    onAreasChangeRef.current = onAreasChange;
    onFieldClickRef.current = onFieldClick;
    onHoverRef.current = onHover;
    resultLayerRef.current = resultLayer;
    selectedFieldIdRef.current = selectedFieldId;
    outlineOnlyRef.current = Boolean(rasterOverlay);
    pinsRef.current = pins;
    focusBoundsRef.current = focusBounds;
  });
  const rasterLayerRef = useRef<L.ImageOverlay | null>(null);
  const searchMarkerRef = useRef<L.CircleMarker | null>(null);
  const [coordQuery, setCoordQuery] = useState('');
  const [coordError, setCoordError] = useState<string | null>(null);

  // Fly to a pasted lat, lng and mark it, so the farm can be found and drawn.
  const searchCoords = () => {
    const map = mapRef.current;
    if (!map) return;
    const p = parseLatLng(coordQuery);
    if (!p) {
      setCoordError('Paste a location as lat, lng, for example 21.05312, 71.41835');
      return;
    }
    setCoordError(null);
    searchMarkerRef.current?.remove();
    searchMarkerRef.current = L.circleMarker([p.lat, p.lng], {
      pane: 'pins',
      radius: 7,
      color: '#ffffff',
      weight: 2,
      fillColor: MAP_COLORS.draw,
      fillOpacity: 1,
      interactive: false,
    })
      .bindTooltip(`${p.lat.toFixed(6)}, ${p.lng.toFixed(6)}`, { permanent: true, direction: 'top', offset: [0, -8] })
      .addTo(map);
    map.setView([p.lat, p.lng], Math.max(map.getZoom(), SEARCH_ZOOM), { animate: true });
  };

  const clearSearch = () => {
    setCoordQuery('');
    setCoordError(null);
    searchMarkerRef.current?.remove();
    searchMarkerRef.current = null;
  };

  const redrawAoi = useCallback(() => {
    const group = aoiGroupRef.current;
    const map = mapRef.current;
    if (!group || !map) return;
    group.clearLayers();

    const hasResult = Boolean(resultLayerRef.current?.features?.length);
    areasRef.current.forEach((a) => {
      const layer = L.geoJSON(
        { type: 'Feature', properties: {}, geometry: a.boundary } as GeoJSON.Feature,
        {
          pane: 'aoiOutline',
          interactive: !hasResult,
          style: {
            color: a.color || MAP_COLORS.draw,
            weight: 2.5,
            fillColor: a.color || MAP_COLORS.draw,
            fill: !hasResult,
            fillOpacity: hasResult ? 0 : 0.12,
            dashArray: '6 4',
          },
        }
      );
      if (!hasResult) {
        layer.bindTooltip(`${a.name} · ${formatHa(a.area_ha)}`, { sticky: true });
      }
      group.addLayer(layer);
    });

    if (areasRef.current.length) {
      const b = group.getBounds();
      if (b.isValid()) {
        map.fitBounds(b, { padding: [40, 40], maxZoom: hasResult ? 17 : 15 });
      }
    }
  }, []);

  const redrawResult = useCallback(() => {
    const group = resultGroupRef.current;
    if (!group) return;
    group.clearLayers();
    resultGeoJsonRef.current = null;
    const fc = resultLayerRef.current;
    if (!fc?.features?.length) return;

    const layer = L.geoJSON(fc, {
      pane: 'fields',
      style: (feature) => {
        const crop = String(feature?.properties?.crop ?? 'Unclassified');
        const color = (feature?.properties?.color as string) || '#B0A89C';
        const named = isNamedCrop(crop);
        const fid = feature?.properties?.field_id;
        const selected =
          selectedFieldIdRef.current != null && fid != null && String(fid) === selectedFieldIdRef.current;
        // Over a raster product the field is an outline only, so the pixels
        // behind its numbers stay visible. Fill opacity 0 keeps it clickable.
        const outlineOnly = outlineOnlyRef.current;
        return {
          color: selected ? '#facc15' : outlineOnly ? '#fafaf9' : '#1c1917',
          weight: selected ? 3.2 : named ? 1.7 : 1.2,
          opacity: selected ? 1 : 0.9,
          fillColor: color,
          fillOpacity: outlineOnly ? 0 : named ? 0.58 : 0.36,
          lineJoin: 'miter' as const,
          // Field edges are already straightened and shared server-side
          // (regularize_partition). Leaflet's default per-polygon screen-space
          // simplification (smoothFactor 1) would move each copy of a shared
          // edge differently and reopen hairline gaps between neighbours.
          smoothFactor: 0,
        };
      },
      onEachFeature: (feature, lyr) => {
        const p = (feature.properties || {}) as Record<string, unknown>;
        lyr.on('click', () => onFieldClickRef.current?.(p));
        // A caller that draws its own hover box (the farm map) turns the Leaflet label off,
        // or passes the exact text to show.
        if (p.tooltip === false) return;
        if (typeof p.tooltip === 'string') {
          lyr.bindTooltip(p.tooltip, { sticky: true, pane: 'tooltipPane' });
          return;
        }
        const crop = String(p.crop ?? 'Unclassified');
        const modelCrop =
          typeof p.model_top_crop === 'string' && p.model_top_crop && p.model_top_crop !== crop
            ? ` (${p.model_top_crop})`
            : '';
        const ha = typeof p.area_ha === 'number' ? p.area_ha.toFixed(2) : '—';
        // Classification fields carry a probability; monitoring fields carry
        // status and stress instead.
        const conf =
          typeof p.confidence === 'number'
            ? `${(p.confidence * 100).toFixed(0)}%`
            : [p.status, p.stress].filter((v) => typeof v === 'string' && v).join(' · ') || '—';
        const note = typeof p.note === 'string' && p.note ? ` · ${p.note}` : '';
        lyr.bindTooltip(`${crop}${modelCrop} · ${ha} ha · ${conf}${note}`, { sticky: true, pane: 'tooltipPane' });
      },
    });
    group.addLayer(layer);
    resultGeoJsonRef.current = layer;

    const pinGroup = pinGroupRef.current;
    pinGroup?.clearLayers();
    if (pinGroup && pinsRef.current) {
      layer.eachLayer((lyr) => {
        const f = (lyr as L.Layer & { feature?: GeoJSON.Feature }).feature;
        const b = (lyr as L.Polygon).getBounds?.();
        if (!f || !b?.isValid()) return;
        const p = (f.properties || {}) as Record<string, unknown>;
        const pin = L.circleMarker(b.getCenter(), {
          pane: 'pins',
          radius: 7,
          color: '#ffffff',
          weight: 2,
          fillColor: (p.color as string) || '#B0A89C',
          fillOpacity: 1,
        });
        const ha = typeof p.area_ha === 'number' ? ` · ${p.area_ha.toFixed(2)} ha` : '';
        pin.bindTooltip(`${String(p.crop ?? 'Farm')}${ha}`, { direction: 'top', offset: [0, -6] });
        pin.on('click', () => onFieldClickRef.current?.(p));
        pinGroup.addLayer(pin);
      });
    }
  }, []);

  const restyleResult = useCallback(() => {
    const layer = resultGeoJsonRef.current;
    if (!layer) return;
    layer.eachLayer((lyr) => {
      layer.resetStyle(lyr);
      const fid = (lyr as L.Layer & { feature?: GeoJSON.Feature }).feature?.properties?.field_id;
      if (selectedFieldIdRef.current != null && fid != null && String(fid) === selectedFieldIdRef.current) {
        (lyr as L.Path).bringToFront?.();
      }
    });
  }, []);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = L.map(containerRef.current, {
      center: [20.5937, 78.9629],
      zoom: 5,
      zoomControl: true,
    });

    map.createPane('labels');
    const labelsPane = map.getPane('labels');
    if (labelsPane) {
      labelsPane.style.zIndex = '450';
      labelsPane.style.pointerEvents = 'none';
    }
    // Raster products sit above the basemap and below the field outlines.
    map.createPane('raster');
    const rasterPane = map.getPane('raster');
    if (rasterPane) {
      rasterPane.style.zIndex = '410';
      rasterPane.style.pointerEvents = 'none';
    }
    map.createPane('fields');
    const fieldsPane = map.getPane('fields');
    if (fieldsPane) fieldsPane.style.zIndex = '420';
    map.createPane('pins');
    const pinsPane = map.getPane('pins');
    if (pinsPane) pinsPane.style.zIndex = '440';
    map.createPane('aoiOutline');
    const aoiPane = map.getPane('aoiOutline');
    if (aoiPane) {
      aoiPane.style.zIndex = '430';
      aoiPane.style.pointerEvents = 'none';
    }

    const esri = L.tileLayer(ESRI_IMAGERY, {
      attribution: 'Tiles &copy; Esri',
      maxZoom: 19,
    });
    const osm = L.tileLayer(OSM_STREETS, {
      attribution: '&copy; OpenStreetMap',
      maxZoom: 19,
    });
    const labels = L.tileLayer(ESRI_LABELS, {
      attribution: 'Labels &copy; Esri',
      maxZoom: 19,
      pane: 'labels',
    });

    esri.addTo(map);
    labels.addTo(map);
    L.control
      .layers(
        { 'Satellite (Esri)': esri, 'Street (OSM)': osm },
        { 'Place names': labels },
        { position: 'topleft' }
      )
      .addTo(map);
    L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(map);

    resultGroupRef.current = L.featureGroup([], { pane: 'fields' }).addTo(map);
    aoiGroupRef.current = L.featureGroup([], { pane: 'aoiOutline' }).addTo(map);
    pinGroupRef.current = L.featureGroup([], { pane: 'pins' }).addTo(map);
    // Pins only while the fields are too small to see (and to click).
    const syncPins = () => {
      const g = pinGroupRef.current;
      if (!g) return;
      const show = map.getZoom() < 14;
      if (show && !map.hasLayer(g)) g.addTo(map);
      if (!show && map.hasLayer(g)) map.removeLayer(g);
    };
    map.on('zoomend', syncPins);

    map.on('pm:create', (e: { layer: L.Layer }) => {
      const poly = e.layer as L.Polygon;
      const latlngs = poly.getLatLngs()[0] as L.LatLng[];
      const ring: number[][] = latlngs.map((ll) => [ll.lng, ll.lat]);
      if (
        ring.length &&
        (ring[0][0] !== ring[ring.length - 1][0] || ring[0][1] !== ring[ring.length - 1][1])
      ) {
        ring.push([...ring[0]]);
      }
      map.removeLayer(poly);

      const geometry: GeoJSON.Polygon = { type: 'Polygon', coordinates: [ring] };
      const current = areasRef.current;
      const next: AreaOfInterest = {
        aoi_id: crypto.randomUUID(),
        name: `Drawn area ${current.filter((a) => a.source === 'drawn').length + 1}`,
        source: 'drawn',
        boundary: geometry,
        area_ha: Math.round(geometryAreaHa(geometry) * 100) / 100,
        centroid: geometryCentroid(geometry),
        color: AOI_COLORS[current.length % AOI_COLORS.length],
      };
      onAreasChangeRef.current([...current, next]);
    });

    mapRef.current = map;
    map.on('mousemove', (e: L.LeafletMouseEvent) =>
      onHoverRef.current?.({ lat: e.latlng.lat, lng: e.latlng.lng, x: e.containerPoint.x, y: e.containerPoint.y })
    );
    map.on('mouseout', () => onHoverRef.current?.(null));
    redrawAoi();
    redrawResult();
    const sizeTimer = window.setTimeout(() => resizeIfLive(map, mapRef.current), 50);

    return () => {
      window.clearTimeout(sizeTimer);
      map.remove();
      mapRef.current = null;
      aoiGroupRef.current = null;
      resultGroupRef.current = null;
      pinGroupRef.current = null;
      resultGeoJsonRef.current = null;
      rasterLayerRef.current = null;
      searchMarkerRef.current = null;
    };
    // Mount-only: handlers read through refs, so this must not re-run.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Draw controls follow readOnly without tearing the map down.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (readOnly) {
      map.pm.removeControls();
      return;
    }
    map.pm.addControls({
      position: 'topright',
      drawMarker: false,
      drawCircle: false,
      drawCircleMarker: false,
      drawPolyline: false,
      drawText: false,
      drawRectangle: true,
      drawPolygon: true,
      editMode: true,
      dragMode: false,
      cutPolygon: false,
      removalMode: false,
      rotateMode: false,
    });
  }, [readOnly]);

  useEffect(() => {
    const shell = shellRef.current;
    if (!shell) return;
    const ro = new ResizeObserver(() => {
      resizeIfLive(mapRef.current, mapRef.current);
    });
    ro.observe(shell);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    redrawAoi();
  }, [areas, redrawAoi]);

  useEffect(() => {
    redrawResult();
    redrawAoi();
    const map = mapRef.current;
    const sizeTimer = map ? window.setTimeout(() => resizeIfLive(map, mapRef.current), 50) : undefined;
    const layer = resultGeoJsonRef.current;
    if (map && fitToResult && layer && !areasRef.current.length) {
      const fb = focusBoundsRef.current;
      const b = fb ? L.latLngBounds(fb) : layer.getBounds();
      if (b.isValid()) map.fitBounds(b, { padding: [40, 40], maxZoom: fb ? 17 : 18 });
      map.fire('zoomend');
    }
    return () => window.clearTimeout(sizeTimer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resultLayer, redrawResult, redrawAoi]);

  // Re-fit when the focus area changes (e.g. "Main area" ↔ "All farms").
  const focusKey = focusBounds ? JSON.stringify(focusBounds) : null;
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusKey || areasRef.current.length) return;
    const b = L.latLngBounds(JSON.parse(focusKey) as [[number, number], [number, number]]);
    if (b.isValid()) map.fitBounds(b, { padding: [40, 40], maxZoom: 17 });
  }, [focusKey]);

  const rasterUrl = rasterOverlay?.url ?? null;
  const rasterBoundsKey = rasterOverlay ? JSON.stringify(rasterOverlay.bounds) : null;
  const rasterOpacity = rasterOverlay?.opacity ?? 1;
  const rasterOpacityRef = useRef(rasterOpacity);
  useLayoutEffect(() => {
    rasterOpacityRef.current = rasterOpacity;
  });

  // The PNG is already reprojected to Web Mercator, so an image overlay on its
  // lat/lon bounds lands on the right pixels. Never re-stretched here.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (rasterLayerRef.current) {
      map.removeLayer(rasterLayerRef.current);
      rasterLayerRef.current = null;
    }
    if (!rasterUrl || !rasterBoundsKey) return;
    const bounds = JSON.parse(rasterBoundsKey) as [[number, number], [number, number]];
    rasterLayerRef.current = L.imageOverlay(rasterUrl, bounds, {
      pane: 'raster',
      opacity: rasterOpacityRef.current,
      interactive: false,
      className: 'raster-overlay',
    }).addTo(map);
  }, [rasterUrl, rasterBoundsKey]);

  useEffect(() => {
    rasterLayerRef.current?.setOpacity(rasterOpacity);
  }, [rasterOpacity]);

  const hasRaster = Boolean(rasterOverlay);
  useEffect(() => {
    restyleResult();
  }, [selectedFieldId, hasRaster, restyleResult]);

  return (
    <div ref={shellRef} className={`classification-map ${heightClass}`}>
      <div ref={containerRef} className="h-full w-full" />
      {!readOnly ? (
        <form
          role="search"
          aria-label="Find a location"
          onSubmit={(e) => {
            e.preventDefault();
            searchCoords();
          }}
          className="absolute top-3 left-1/2 -translate-x-1/2 z-[1000] w-[min(380px,calc(100%-140px))] pointer-events-auto"
        >
          <div className="flex items-center gap-1 rounded-lg bg-white shadow-md border border-stone-300 pl-3 pr-1 py-1">
            <input
              type="text"
              inputMode="decimal"
              value={coordQuery}
              onChange={(e) => {
                setCoordQuery(e.target.value);
                if (coordError) setCoordError(null);
              }}
              placeholder="Paste lat, lng (e.g. 21.05312, 71.41835)"
              aria-label="Latitude and longitude"
              aria-invalid={coordError ? true : undefined}
              className="flex-1 min-w-0 bg-transparent text-[13px] text-stone-800 placeholder-stone-400 outline-none"
            />
            {coordQuery ? (
              <button type="button" onClick={clearSearch} aria-label="Clear location"
                className="px-1.5 text-stone-400 hover:text-stone-700 text-sm leading-none">
                ×
              </button>
            ) : null}
            <button type="submit"
              className="rounded-md bg-stone-900 px-2.5 py-1 text-[12px] font-medium text-white hover:bg-stone-700">
              Go
            </button>
          </div>
          {coordError ? (
            <p role="alert" className="mt-1 rounded-md bg-white/95 px-2 py-1 text-[12px] text-red-700 shadow">
              {coordError}
            </p>
          ) : null}
        </form>
      ) : null}
      {toolbar ? (
        <div className="absolute top-3 right-3 z-[1100] pointer-events-auto">{toolbar}</div>
      ) : null}
      {overlay ? (
        <div className="absolute bottom-7 right-3 z-[1000] pointer-events-auto">{overlay}</div>
      ) : null}
      {legend && legend.length > 0 ? (
        <div className="classification-legend">
          <p className="classification-legend-title">Legend</p>
          {legend
            .filter((s) => s.area_ha > 0)
            .map((s) => (
              <div key={s.crop} className="classification-legend-row">
                <span
                  className="classification-legend-swatch"
                  style={{ background: classColor(s.crop) }}
                  aria-hidden
                />
                <span className="truncate">{s.crop}</span>
                <span className="tabular-nums text-stone-500">{formatHa(s.area_ha)}</span>
              </div>
            ))}
        </div>
      ) : null}
    </div>
  );
}
