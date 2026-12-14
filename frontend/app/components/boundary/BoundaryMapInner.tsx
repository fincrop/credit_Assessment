'use client';

import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { GROUP_STYLE, LINE_DRAWN, LINE_SUGGESTED, type GroupFeature } from './boundaryStyle';

type Geom = { type?: string; coordinates?: unknown } | null | undefined;

const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';

export default function BoundaryMapInner({ drawn, suggested, groups, height = 300 }: {
  drawn?: Geom;
  suggested?: Geom;
  groups?: GroupFeature[];
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);

  useEffect(() => {
    if (!box.current) return;
    const m = L.map(box.current, { zoomControl: true, attributionControl: false, scrollWheelZoom: false });
    map.current = m;
    L.tileLayer(ESRI, { maxZoom: 19 }).addTo(m);
    const layers: L.Layer[] = [];
    for (const f of groups ?? []) {
      const s = GROUP_STYLE[f.properties.group];
      if (!s || !f.geometry) continue;
      layers.push(L.geoJSON(f as unknown as GeoJSON.Feature, {
        style: { color: s.color, weight: 0, fillColor: s.color, fillOpacity: 0.45 },
      }).addTo(m));
    }
    if (drawn) {
      layers.push(L.geoJSON(drawn as unknown as GeoJSON.GeoJsonObject, {
        style: { color: LINE_DRAWN, weight: 2.5, dashArray: '6 4', fill: false },
      }).addTo(m));
    }
    if (suggested) {
      layers.push(L.geoJSON(suggested as unknown as GeoJSON.GeoJsonObject, {
        style: { color: LINE_SUGGESTED, weight: 3, fill: false },
      }).addTo(m));
    }
    const bounds = L.featureGroup(layers as L.Layer[]).getBounds();
    if (bounds.isValid()) m.fitBounds(bounds.pad(0.35));
    else m.setView([22.3, 70.8], 15);
    return () => { m.remove(); map.current = null; };
  }, [drawn, suggested, groups]);

  return <div ref={box} style={{ height }} className="w-full overflow-hidden rounded-[10px] border border-rule" />;
}
