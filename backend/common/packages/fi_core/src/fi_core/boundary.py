"""Boundary check with sowing cohorts (S18, docs/deep-research-report-reviewed.md section 6.6).

Shared science: Farm Monitoring parcels, Classification & Monitoring fields and ESG plots all
use this one function. Pure numpy (+ scipy.ndimage for connected patches): no Earth Engine,
no storage, no component imports. The caller cuts a window around one boundary and passes:

    dates     clear-look dates (T)
    ndvi      (T, h, w) Sentinel-2 NDVI on the window, NaN where cloudy / missing
    inside    (h, w) pixels whose centre is inside the drawn line
    ring      (h, w) pixels just outside the line that belong to no other field

It answers what the pixels say about the line, once the crop is visible:

    consistent      the crop fills the line
    mixed_sowing    two sowing cohorts >= 21 days apart inside one line (each kept as a zone)
    foreign_area    other crop / non-crop (bund, trees, fallow, a neighbour's crop) >= 15 % of the line
    extends_beyond  the same field continues outside the line: a connected patch at least
                    extend_min_share of the field, matching it as closely as the field's own pixels
                    match each other (a same-crop neighbour sown days apart is only reported as
                    adjoining land, D-6)
    displaced       moving the line 10-20 m clearly fits the crop better (GPS / drawing offset)
    mismatch        the main cohort covers under half of the crop pixels, or the crop is disputed
    too_early / insufficient_data / not_assessed

It never redraws a boundary: it returns a *suggested* mask that a person must accept.
It never says why an area differs (a neighbour's crop, resowing, waterlogging...).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Optional

import numpy as np

METHOD_VERSION = "boundary_v2"           # v2 (D-6): extends_beyond needs a same-field match, not only same crop
NON_CROP, MAIN, SECOND, OTHER, UNOBSERVED, ADJOINING = 0, 1, 2, 3, 4, 5
CLASS_NAMES = {NON_CROP: "non_crop", MAIN: "main", SECOND: "second_sowing", OTHER: "other_crop",
               UNOBSERVED: "unobserved", ADJOINING: "adjoining_same_crop"}
SHIFTS_8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


@lru_cache(maxsize=1)
def params() -> dict:
    """Thresholds (fi_knowledge data/boundary/check.yaml)."""
    import yaml
    from fi_knowledge import DATA_DIR

    raw = yaml.safe_load((DATA_DIR / "boundary" / "check.yaml").read_text(encoding="utf-8")) or {}
    return {**raw.get("params", {}), "_status": raw.get("status"), "_source": raw.get("source")}


@dataclass
class BoundaryResult:
    status: str
    reason: str = ""
    shares: dict = field(default_factory=dict)            # share of the inside pixels per class
    effective_pixels: int = 0                              # main-cohort pixels inside the line
    inside_pixels: int = 0
    extension_pixels: int = 0
    adjoining_pixels: int = 0                              # same crop next to the line, not the same field (info)
    shift_px: Optional[tuple[int, int]] = None             # (rows, cols) the line should move
    shift_gain: Optional[float] = None
    zones: list = field(default_factory=list)              # cohorts: kind, share, green-up median
    labels: Optional[np.ndarray] = None                    # (h, w) class per pixel (-1 outside the window's interest)
    suggested: Optional[np.ndarray] = None                 # (h, w) bool, or None when no new line is suggested
    method_version: str = METHOD_VERSION

    def summary(self) -> dict:
        return {"status": self.status, "reason": self.reason, "shares": self.shares,
                "effective_pixels": self.effective_pixels, "inside_pixels": self.inside_pixels,
                "extension_pixels": self.extension_pixels, "adjoining_pixels": self.adjoining_pixels,
                "shift_px": list(self.shift_px) if self.shift_px else None, "shift_gain": self.shift_gain,
                "zones": self.zones, "method_version": self.method_version,
                "params_status": params().get("_status")}


# ── per-pixel timing ───────────────────────────────────────────────────────
def _running_median3(v: np.ndarray) -> np.ndarray:
    """3-look running median along the first axis, ignoring NaN (residual haze, single bad looks)."""
    out = v.copy()
    for t in range(v.shape[0]):
        lo, hi = max(0, t - 1), min(v.shape[0], t + 2)
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                out[t] = np.nanmedian(v[lo:hi], axis=0)
    return out


def pixel_features(dates: list[date], ndvi: np.ndarray, p: Optional[dict] = None) -> dict:
    """Per pixel: n looks, amplitude, minimum, green-up day and peak day (day numbers), smoothed curve."""
    p = p or params()
    T = ndvi.shape[0]
    flat = ndvi.reshape(T, -1).astype(np.float64)
    n = np.isfinite(flat).sum(axis=0)
    sm = _running_median3(flat)
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            lo = np.nanpercentile(sm, 5, axis=0)
            hi = np.nanpercentile(sm, 95, axis=0)
    amp = hi - lo
    dnum = np.array([d.toordinal() for d in dates], dtype=np.float64)
    peak = np.full(flat.shape[1], np.nan)
    green = np.full(flat.shape[1], np.nan)
    for j in np.nonzero(n >= p["min_looks"])[0]:
        col = sm[:, j]
        ok = np.isfinite(col)
        if ok.sum() < 3:
            continue
        k = int(np.nanargmax(col))
        peak[j] = dnum[k]
        rise = lo[j] + 0.3 * amp[j]
        bare = lo[j] + 0.15 * amp[j]
        seen_bare = False
        for t in range(0, k + 1):
            if not ok[t]:
                continue
            if col[t] <= bare:
                seen_bare = True
            elif seen_bare and col[t] >= rise:
                green[j] = dnum[t]
                break
    shape = ndvi.shape[1:]
    return {"n": n.reshape(shape), "amp": amp.reshape(shape), "lo": lo.reshape(shape),
            "green": green.reshape(shape), "peak": peak.reshape(shape), "curve": sm}


def _corr_with(curve: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Pearson correlation of every pixel curve (T, N) with ``ref`` (T) over the looks both have."""
    out = np.full(curve.shape[1], np.nan)
    rf = np.isfinite(ref)
    for j in range(curve.shape[1]):
        ok = rf & np.isfinite(curve[:, j])
        if ok.sum() >= 4:
            a, b = curve[ok, j], ref[ok]
            if a.std() > 1e-6 and b.std() > 1e-6:
                out[j] = float(np.corrcoef(a, b)[0, 1])
    return out


def _otsu_split(values: np.ndarray) -> Optional[float]:
    """Threshold that best splits 1-D ``values`` into two groups (minimum within-group variance)."""
    v = np.sort(values)
    if v.size < 4:
        return None
    best, best_t = None, None
    for i in range(1, v.size):
        a, b = v[:i], v[i:]
        within = a.var() * a.size + b.var() * b.size
        if best is None or within < best:
            best, best_t = within, (v[i - 1] + v[i]) / 2.0
    return best_t


def _merge_small(labels: np.ndarray, region: np.ndarray, cls: int, into: int, min_px: int) -> None:
    from scipy import ndimage

    comp, k = ndimage.label((labels == cls) & region, structure=np.ones((3, 3)))
    for i in range(1, k + 1):
        m = comp == i
        if m.sum() < min_px:
            labels[m] = into


# ── the check ──────────────────────────────────────────────────────────────
def check(dates: list[date], ndvi: np.ndarray, inside: np.ndarray, ring: np.ndarray, *,
          as_of: date, sowing: Optional[date] = None, pixel_class: str = "field_map",
          crop_disputed: bool = False, p: Optional[dict] = None) -> BoundaryResult:
    p = p or params()
    inside = inside.astype(bool)
    ring = ring.astype(bool) & ~inside
    n_in = int(inside.sum())
    if pixel_class == "village_context" or n_in < 8:
        return BoundaryResult("not_assessed", "Plot too small for a pixel-level boundary check.", inside_pixels=n_in)
    if sowing is not None and (as_of - sowing).days < p["canopy_visible_das"]:
        return BoundaryResult("too_early", "The crop canopy is not visible yet.", inside_pixels=n_in)

    f = pixel_features(dates, ndvi, p)
    h, w = inside.shape
    labels = np.full((h, w), -1, dtype=np.int16)
    observed = f["n"] >= p["min_looks"]
    region = inside | ring
    labels[region & ~observed] = UNOBSERVED
    crop = observed & (f["amp"] >= p["min_amplitude"]) & ~(f["lo"] >= p["evergreen_min_ndvi"])
    labels[region & observed & ~crop] = NON_CROP

    crop_in = crop & inside
    if crop_in.sum() < 8:
        if (observed & inside).sum() < 8:
            return BoundaryResult("insufficient_data", "Too few clear looks of this field.", inside_pixels=n_in)
        return BoundaryResult("mismatch", "Almost no crop cycle inside the line.", inside_pixels=n_in,
                              shares=_shares(labels, inside), labels=labels)

    # Cohorts by green-up date (field_map only); everything else in one main cohort.
    g = f["green"]
    g_in = g[crop_in & np.isfinite(g)]
    second_mask = np.zeros_like(inside)
    zones = []
    main_sel = crop_in.copy()
    if pixel_class == "field_map" and g_in.size >= 2 * p["cohort_min_pixels"]:
        cut = _otsu_split(g_in)
        if cut is not None:
            early = crop_in & np.isfinite(g) & (g <= cut)
            late = crop_in & np.isfinite(g) & (g > cut)
            ne, nl = int(early.sum()), int(late.sum())
            if min(ne, nl) >= p["cohort_min_pixels"] and min(ne, nl) / max(1, int(crop_in.sum())) >= p["cohort_min_share"] \
                    and abs(float(np.median(g[late])) - float(np.median(g[early]))) >= p["cohort_gap_days"]:
                small = late if ne >= nl else early
                second_mask = small
                main_sel = crop_in & ~small

    # Shape of the main cohort, and how every crop pixel compares with it.
    curve = f["curve"]
    flat_main = main_sel.reshape(-1)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ref = np.nanmedian(curve[:, flat_main], axis=1)
    corr = _corr_with(curve, ref).reshape(h, w)
    g_main = float(np.nanmedian(g[main_sel])) if np.isfinite(g[main_sel]).any() else None
    gap = np.abs(g - g_main) if g_main is not None else np.zeros_like(g)
    other = crop_in & ~second_mask & ((corr < p["other_crop_corr"]) |
                                      (np.isfinite(gap) & (gap > p["other_crop_gap_days"])))
    labels[crop_in] = MAIN
    labels[second_mask] = SECOND
    labels[other] = OTHER
    for cls in (OTHER, NON_CROP, SECOND):
        _merge_small(labels, inside, cls, MAIN, p["min_patch_pixels"])
    if (labels[inside] == SECOND).sum() < p["cohort_min_pixels"]:
        labels[inside & (labels == SECOND)] = MAIN
    if pixel_class == "field_map" and (labels == SECOND).any():
        for kind, cls in (("main", MAIN), ("second_sowing", SECOND)):
            sel = inside & (labels == cls)
            gm = g[sel & np.isfinite(g)]
            zones.append({"kind": kind, "share": round(float(sel.sum()) / n_in, 3),
                          "pixels": int(sel.sum()),
                          "greenup": date.fromordinal(int(np.median(gm))).isoformat() if gm.size else None})

    # The same crop continuing outside the line.
    from scipy import ndimage
    like_main = crop & (np.nan_to_num(corr, nan=-1) >= p["ring_match_corr"]) & \
        (~np.isfinite(gap) | (gap <= p["ring_match_gap_days"]))
    ext_cand = ring & like_main
    labels[ring & crop] = OTHER
    labels[ext_cand] = MAIN
    touching = ndimage.binary_dilation(inside, structure=np.ones((3, 3)))
    comp, k = ndimage.label(ext_cand, structure=np.ones((3, 3)))
    extension = np.zeros_like(inside)
    for i in range(1, k + 1):
        m = comp == i
        if m.sum() >= p["min_patch_pixels"] and (m & touching).any():
            extension |= m
    # D-6: at 10 m a neighbour's field of the same crop sown a few days apart looks like "the
    # field continues". Only a patch that matches the main cohort as closely as the field's own
    # pixels match each other (green-up inside the field's own spread, correlation at least the
    # field's lower quartile), and that is a real share of the field, is "the same field".
    adjoining = np.zeros_like(inside)
    if extension.any():
        main_in = inside & (labels == MAIN)
        g_own = g[main_in & np.isfinite(g)]
        c_own = corr[main_in & np.isfinite(corr)]
        g_ext = g[extension & np.isfinite(g)]
        c_ext = corr[extension & np.isfinite(corr)]
        spread = p["extend_min_gap_days"]
        if g_own.size:
            spread = max(spread, 1.4826 * float(np.median(np.abs(g_own - np.median(g_own)))))
        same_field = bool(
            extension.sum() >= p["extend_min_share"] * n_in and g_ext.size and c_ext.size and c_own.size
            and g_main is not None and abs(float(np.median(g_ext)) - g_main) <= spread
            and float(np.median(c_ext)) >= float(np.percentile(c_own, 25)))
        if not same_field:
            adjoining, extension = extension, np.zeros_like(inside)
            labels[adjoining] = ADJOINING

    # Does a small shift of the whole line fit the crop clearly better?
    def share_main(mask: np.ndarray) -> float:
        obs = mask & observed
        return float((obs & like_main).sum()) / max(1, int(obs.sum()))

    def shifted(dr: int, dc: int) -> np.ndarray:
        out = np.zeros_like(inside)
        r0, r1 = max(0, dr), min(h, h + dr)
        c0, c1 = max(0, dc), min(w, w + dc)
        out[r0:r1, c0:c1] = inside[r0 - dr:r1 - dr, c0 - dc:c1 - dc]
        return out

    s0 = share_main(inside)
    best = (0.0, None)
    for step in p["shift_pixels"]:
        for dr, dc in SHIFTS_8:
            m = shifted(dr * step, dc * step)
            if m.sum() < 0.9 * n_in:          # shifted off the window: not comparable
                continue
            gain = share_main(m) - s0
            back = share_main(shifted(-dr * step, -dc * step)) - s0
            if gain > best[0] and back <= 0:
                best = (gain, (dr * step, dc * step))

    shares = _shares(labels, inside)
    crop_share = shares.get("main", 0) + shares.get("second_sowing", 0) + shares.get("other_crop", 0)
    main_of_crop = (shares.get("main", 0) + shares.get("second_sowing", 0)) / crop_share if crop_share else 0.0
    res = BoundaryResult("consistent", shares=shares, effective_pixels=int((inside & (labels == MAIN)).sum()),
                         inside_pixels=n_in, extension_pixels=int(extension.sum()),
                         adjoining_pixels=int(adjoining.sum()), zones=zones, labels=labels)
    if crop_disputed or main_of_crop < p["mismatch_main_share"]:
        res.status, res.reason = "mismatch", ("The crop check disputes the declared crop." if crop_disputed else
                                              "The main crop covers under half of the crop pixels.")
        return res
    if best[1] is not None and best[0] >= p["shift_min_gain"]:
        res.status, res.reason = "displaced", "Moving the line fits the crop clearly better."
        res.shift_px, res.shift_gain = best[1], round(best[0], 3)
        res.suggested = shifted(*best[1])
        return res
    if extension.any():
        res.status, res.reason = "extends_beyond", "The same crop continues outside the line."
        res.suggested = inside | extension
        return res
    foreign = shares.get("other_crop", 0) + shares.get("non_crop", 0)
    if foreign >= p["foreign_min_share"]:
        res.status, res.reason = "foreign_area", "Part of the line is another crop or not crop."
        res.suggested = inside & np.isin(labels, (MAIN, SECOND))
        return res
    if zones:
        res.status, res.reason = "mixed_sowing", "Two sowing dates inside one line; each is kept as a zone."
        return res
    res.reason = "The crop fills the line."
    if res.adjoining_pixels:
        res.reason += " The same crop grows on adjoining land (a neighbour's field, shown for information)."
    return res


def _shares(labels: np.ndarray, inside: np.ndarray) -> dict:
    n = max(1, int(inside.sum()))
    return {name: round(float((inside & (labels == cls)).sum()) / n, 3) for cls, name in CLASS_NAMES.items()
            if cls != ADJOINING}                     # ring-only class, never inside the line
