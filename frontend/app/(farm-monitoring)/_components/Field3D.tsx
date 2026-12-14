'use client';

/**
 * 3D field view: the farm's value grid drawn as a block of crop columns.
 *
 * Each column is one cell of the satellite value grid (about 10 m of ground,
 * resampled): its colour is the map legend colour and its height is the index
 * value on a fixed scale for that index, so a dip in the canopy reads as a dip
 * in the field. Drag (or the buttons) to turn the field. It shows the index,
 * not a plant count: 10 m imagery cannot count plants.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import type { RasterLegend, ValueGrid } from '../_lib/types';

/** Value → height scale per index: fixed, so two dates compare honestly. */
const HEIGHT_RANGE: Record<string, [number, number]> = {
  ndvi: [0, 1],
  ndre: [0, 0.6],
  ndmi: [-0.3, 0.55],
  ndwi: [-0.5, 0.35],
  anomaly: [-3, 1.5],
  vh: [-28, -12],
  vv: [-20, -4],
};

const MAX_CELLS = 44;
const ELEV = (38 * Math.PI) / 180;

function colorFor(legend: RasterLegend | undefined, v: number): string {
  if (!legend) return '#4FAE48';
  if (legend.kind === 'classes') return legend.classes.find((c) => c.value === Math.round(v))?.color ?? legend.no_data;
  let out = legend.classes[0];
  for (const c of legend.classes) if (c.min == null || v >= c.min) out = c;
  return out.color;
}

function shade(hex: string, k: number): string {
  const n = parseInt(hex.replace('#', '').slice(0, 6), 16);
  const r = Math.round(((n >> 16) & 255) * k);
  const g = Math.round(((n >> 8) & 255) * k);
  const b = Math.round((n & 255) * k);
  return `rgb(${Math.min(255, r)},${Math.min(255, g)},${Math.min(255, b)})`;
}

interface Cell { x: number; y: number; v: number; h: number; color: string }

/** Block-average the grid down to at most MAX_CELLS a side; a cell needs half its pixels valid. */
function cellsOf(grid: ValueGrid, product: string, legend?: RasterLegend): { cells: Cell[]; w: number; h: number; f: number } {
  const f = Math.max(1, Math.ceil(Math.max(grid.width, grid.height) / MAX_CELLS));
  const w = Math.ceil(grid.width / f);
  const h = Math.ceil(grid.height / f);
  const isClass = legend?.kind === 'classes';
  const [lo, hi] = HEIGHT_RANGE[product] ?? [0, 1];
  const cells: Cell[] = [];
  for (let r = 0; r < h; r++) {
    for (let c = 0; c < w; c++) {
      const vals: number[] = [];
      let n = 0;
      for (let rr = r * f; rr < Math.min(grid.height, (r + 1) * f); rr++) {
        for (let cc = c * f; cc < Math.min(grid.width, (c + 1) * f); cc++) {
          n++;
          const v = grid.values[rr * grid.width + cc];
          if (v != null) vals.push(v);
        }
      }
      if (!vals.length || vals.length < n / 2) continue;
      let v: number;
      if (isClass) {
        const counts = new Map<number, number>();
        for (const x of vals) counts.set(Math.round(x), (counts.get(Math.round(x)) ?? 0) + 1);
        v = [...counts.entries()].sort((a, b) => b[1] - a[1])[0][0];
      } else {
        v = vals.reduce((a, b) => a + b, 0) / vals.length;
      }
      const t = isClass ? 0.45 : Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
      cells.push({ x: c - w / 2 + 0.5, y: -(r - h / 2 + 0.5), v, h: 0.04 + t, color: colorFor(legend, v) });
    }
  }
  return { cells, w, h, f };
}

/* ------------------------------------------------------------------ satellite base */

const R = 6378137;
const WORLD = 2 * Math.PI * R;
const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile';

interface Basemap {
  img: HTMLCanvasElement;
  /** Web Mercator x of the image's left edge and y of its top edge, metres per image pixel. */
  left: number;
  top: number;
  res: number;
}

/**
 * Esri World Imagery tiles covering [left, bottom, right, top] (EPSG:3857), stitched
 * into one canvas. The image is only drawn, never read back, so tiles need no CORS.
 */
async function loadBasemap(ext: [number, number, number, number]): Promise<Basemap | null> {
  const [l, b, r, t] = ext;
  const z = Math.max(1, Math.min(18, Math.floor(Math.log2((WORLD * 4) / Math.max(1, r - l)))));
  const res = WORLD / (256 * 2 ** z);
  const tile = 256 * res;
  const x0 = Math.floor((l + WORLD / 2) / tile);
  const x1 = Math.floor((r + WORLD / 2) / tile);
  const y0 = Math.floor((WORLD / 2 - t) / tile);
  const y1 = Math.floor((WORLD / 2 - b) / tile);
  if ((x1 - x0 + 1) * (y1 - y0 + 1) > 49) return null;
  const cv = document.createElement('canvas');
  cv.width = (x1 - x0 + 1) * 256;
  cv.height = (y1 - y0 + 1) * 256;
  const ctx = cv.getContext('2d');
  if (!ctx) return null;
  const jobs: Promise<boolean>[] = [];
  for (let x = x0; x <= x1; x++) {
    for (let y = y0; y <= y1; y++) {
      jobs.push(new Promise((resolve) => {
        const img = new Image();
        img.onload = () => { ctx.drawImage(img, (x - x0) * 256, (y - y0) * 256); resolve(true); };
        img.onerror = () => resolve(false);
        img.src = `${ESRI}/${z}/${y}/${x}`;
      }));
    }
  }
  const ok = await Promise.all(jobs);
  if (!ok.some(Boolean)) return null;
  return { img: cv, left: -WORLD / 2 + x0 * tile, top: WORLD / 2 - y0 * tile, res };
}

export function Field3D({ grid, legend, product, heightClass, loading }: {
  grid: ValueGrid | null;
  legend?: RasterLegend;
  product: string;
  heightClass: string;
  loading?: boolean;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [angle, setAngle] = useState(-Math.PI / 5);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const drag = useRef<{ x: number; a: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [showBase, setShowBase] = useState(true);
  // 1 = the farm fills about two thirds of the view; the ground always covers the whole view.
  const [zoom, setZoom] = useState(1);
  const [base, setBase] = useState<Basemap | null>(null);

  const data = useMemo(() => (grid ? cellsOf(grid, product, legend) : null), [grid, product, legend]);

  // Ground loaded around the farm, in cells: enough that the satellite ground fills the whole
  // view at every zoom and angle (zooming out stops where the ground would run out).
  const margin = data ? Math.max(30, Math.round(Math.max(data.w, data.h) * 3)) : 0;
  const cellM = useMemo(() => (grid && data
    ? { x: ((grid.bounds_3857[2] - grid.bounds_3857[0]) / grid.width) * data.f, y: ((grid.bounds_3857[3] - grid.bounds_3857[1]) / grid.height) * data.f }
    : null), [grid, data]);
  const extKey = grid && cellM
    ? [grid.bounds_3857[0] - margin * cellM.x, grid.bounds_3857[1] - margin * cellM.y,
      grid.bounds_3857[2] + margin * cellM.x, grid.bounds_3857[3] + margin * cellM.y].map((v) => Math.round(v)).join(',')
    : null;

  useEffect(() => {
    if (!showBase || !extKey) return;
    let live = true;
    void loadBasemap(extKey.split(',').map(Number) as [number, number, number, number]).then((b) => live && setBase(b));
    return () => {
      live = false;
    };
  }, [showBase, extKey]);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    // Wheel zoom; a native listener, because React's wheel handler cannot stop the page scrolling.
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setZoom((z) => Math.max(0.4, Math.min(5, z * Math.exp(-e.deltaY * 0.0015))));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      ro.disconnect();
      el.removeEventListener('wheel', onWheel);
    };
  }, []);

  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv || !size.w || !size.h) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(size.w * dpr);
    cv.height = Math.round(size.h * dpr);
    const ctx = cv.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    if (!data || !data.cells.length) return;
    ctx.fillStyle = '#22352B'; // ground colour under the imagery while tiles load
    ctx.fillRect(0, 0, size.w, size.h);

    const side = Math.max(data.w, data.h);
    const zScale = side * 0.32;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    const sE = Math.sin(ELEV);
    const cE = Math.cos(ELEV);
    const rot = (x: number, y: number): [number, number] => [x * cos - y * sin, x * sin + y * cos];
    const proj = (x: number, y: number, z: number): [number, number] => {
      const [rx, ry] = rot(x, y);
      return [rx, -ry * sE - z * zScale * cE];
    };

    // Fit the farm (ground to full column height) into about two thirds of the view, times zoom.
    const hw = data.w / 2;
    const hh = data.h / 2;
    const gw = hw + margin;
    const gh = hh + margin;
    const pts: Array<[number, number]> = [];
    for (const [x, y] of [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]]) {
      pts.push(proj(x, y, 0));
      pts.push(proj(x, y, 1.05));
    }
    const minX = Math.min(...pts.map((p) => p[0]));
    const maxX = Math.max(...pts.map((p) => p[0]));
    const minY = Math.min(...pts.map((p) => p[1]));
    const maxY = Math.max(...pts.map((p) => p[1]));
    let s = Math.min(size.w / (maxX - minX), size.h / (maxY - minY)) * 0.66 * zoom;
    const midX = (minX + maxX) / 2;
    const midY = (minY + maxY) / 2;
    // The ground (z = 0) under each corner of the view: it must lie inside the loaded plate,
    // so the imagery always covers the whole view. Zooming out stops at that limit.
    const reach = (sc: number) => {
      let ax = 0;
      let ay = 0;
      for (const [X, Y] of [[0, 0], [size.w, 0], [size.w, size.h], [0, size.h]]) {
        const px = (X - size.w / 2) / sc + midX;
        const py = (Y - size.h / 2) / sc + midY;
        const ry = -py / sE;
        ax = Math.max(ax, Math.abs(px * cos + ry * sin));
        ay = Math.max(ay, Math.abs(-px * sin + ry * cos));
      }
      return Math.max(ax / gw, ay / gh);
    };
    for (let i = 0; i < 3 && reach(s) > 0.98; i++) s *= reach(s) / 0.98;
    const ox = size.w / 2 - midX * s;
    const oy = size.h / 2 - midY * s;
    const P = (x: number, y: number, z: number): [number, number] => {
      const [px, py] = proj(x, y, z);
      return [ox + px * s, oy + py * s];
    };
    const quad = (a: [number, number], b: [number, number], c: [number, number], d: [number, number], fill: string) => {
      ctx.beginPath();
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
      ctx.lineTo(c[0], c[1]);
      ctx.lineTo(d[0], d[1]);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    };

    // Ground plate: satellite imagery laid on the ground plane, or a plain plate.
    const plate = [P(-gw, -gh, 0), P(gw, -gh, 0), P(gw, gh, 0), P(-gw, gh, 0)] as const;
    if (showBase && base && grid && cellM) {
      // Ground projection is affine, so one transform maps image pixels straight to screen.
      const [left, , , top] = grid.bounds_3857;
      const au = base.res / cellM.x;
      const av = base.res / cellM.y;
      const x0 = (base.left - left) / cellM.x - hw;
      const y0 = (base.top - top) / cellM.y + hh;
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(plate[0][0], plate[0][1]);
      for (const q of plate.slice(1)) ctx.lineTo(q[0], q[1]);
      ctx.closePath();
      ctx.clip();
      ctx.setTransform(
        dpr * s * cos * au, -dpr * s * sE * sin * au,
        dpr * s * sin * av, dpr * s * sE * cos * av,
        dpr * (ox + s * (x0 * cos - y0 * sin)), dpr * (oy - s * sE * (x0 * sin + y0 * cos)),
      );
      ctx.drawImage(base.img, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = 'rgba(15,29,24,0.28)'; // dim the base so the crop columns stay the subject
      ctx.fill();
      ctx.restore();
      ctx.strokeStyle = 'rgba(255,255,255,0.25)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(plate[0][0], plate[0][1]);
      for (const q of plate.slice(1)) ctx.lineTo(q[0], q[1]);
      ctx.closePath();
      ctx.stroke();
    } else {
      quad(plate[0], plate[1], plate[2], plate[3], 'rgba(255,255,255,0.05)');
    }

    // Far to near: larger rotated y is further from the viewer.
    const order = [...data.cells].sort((a, b) => rot(b.x, b.y)[1] - rot(a.x, a.y)[1]);
    const g = 0.42; // half-width of a column; a hairline gap keeps the rows readable
    const sides: Array<{ dx: number; dy: number; c: [[number, number], [number, number]] }> = [
      { dx: 0, dy: -1, c: [[-g, -g], [g, -g]] },
      { dx: 1, dy: 0, c: [[g, -g], [g, g]] },
      { dx: 0, dy: 1, c: [[g, g], [-g, g]] },
      { dx: -1, dy: 0, c: [[-g, g], [-g, -g]] },
    ];
    for (const cell of order) {
      for (const sd of sides) {
        const [nx, ny] = rot(sd.dx, sd.dy);
        if (ny >= 0) continue; // faces away from the viewer
        const [[ax, ay], [bx, by]] = sd.c;
        const light = 0.62 + 0.22 * nx;
        quad(
          P(cell.x + ax, cell.y + ay, 0), P(cell.x + bx, cell.y + by, 0),
          P(cell.x + bx, cell.y + by, cell.h), P(cell.x + ax, cell.y + ay, cell.h),
          shade(cell.color, light),
        );
      }
      quad(
        P(cell.x - g, cell.y - g, cell.h), P(cell.x + g, cell.y - g, cell.h),
        P(cell.x + g, cell.y + g, cell.h), P(cell.x - g, cell.y + g, cell.h),
        shade(cell.color, 1.06),
      );
    }

    // North arrow.
    const [nx, ny] = rot(0, 1);
    const cx = size.w - 34;
    const cy = size.h - 40;
    ctx.strokeStyle = 'rgba(255,255,255,0.7)';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + nx * 16, cy - ny * 16 * sE);
    ctx.stroke();
    ctx.fillStyle = 'rgba(255,255,255,0.85)';
    ctx.font = '600 11px ui-monospace, monospace';
    ctx.textAlign = 'center';
    ctx.fillText('N', cx + nx * 24, cy - ny * 24 * sE + 4);
  }, [data, angle, size, base, showBase, margin, grid, cellM, zoom]);

  const turn = (d: number) => setAngle((a) => a + d);

  return (
    <div ref={boxRef}
         className={`relative select-none overflow-hidden bg-[radial-gradient(ellipse_at_50%_35%,#24463A_0%,#0F1D18_70%)] ${heightClass}`}
         onPointerDown={(e) => { drag.current = { x: e.clientX, a: angle }; setDragging(true); (e.target as HTMLElement).setPointerCapture?.(e.pointerId); }}
         onPointerMove={(e) => { if (drag.current) setAngle(drag.current.a + (e.clientX - drag.current.x) / 140); }}
         onPointerUp={() => { drag.current = null; setDragging(false); }}
         onDoubleClick={() => { setAngle(-Math.PI / 5); setZoom(1); }}
         style={{ cursor: dragging ? 'grabbing' : 'grab', touchAction: 'pan-y' }}>
      <canvas ref={canvasRef} className="h-full w-full" role="img"
              aria-label="3D view of the farm: each column is one satellite cell, its height and colour show the selected index" />
      {(!grid || !data?.cells.length) && (
        <p className="pointer-events-none absolute inset-0 grid place-items-center text-xs text-shell-muted">
          {loading ? 'Loading the field values…' : 'No cloud-free values for this date'}
        </p>
      )}
      <div className="absolute bottom-3 left-3 z-10 flex items-center gap-1">
        <button type="button" aria-label="Turn left" onClick={() => turn(-Math.PI / 8)}
                className="grid h-8 w-8 place-items-center rounded-[7px] bg-shell/85 text-white hover:bg-shell-3">⟲</button>
        <button type="button" aria-label="Turn right" onClick={() => turn(Math.PI / 8)}
                className="grid h-8 w-8 place-items-center rounded-[7px] bg-shell/85 text-white hover:bg-shell-3">⟳</button>
        <button type="button" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(5, z * 1.3))}
                className="ml-1 grid h-8 w-8 place-items-center rounded-[7px] bg-shell/85 text-base text-white hover:bg-shell-3">+</button>
        <button type="button" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.4, z / 1.3))}
                className="grid h-8 w-8 place-items-center rounded-[7px] bg-shell/85 text-base text-white hover:bg-shell-3">−</button>
        <button type="button" aria-pressed={showBase} onClick={() => setShowBase((v) => !v)}
                className={`ml-1 h-8 rounded-[7px] px-2.5 text-[11px] ${showBase ? 'bg-brand font-semibold text-brand-ink' : 'bg-shell/85 text-white hover:bg-shell-3'}`}>
          Satellite base
        </button>
        <span className="ml-1 text-[11px] text-shell-muted">Drag to turn · scroll to zoom · height = index value</span>
      </div>
    </div>
  );
}
