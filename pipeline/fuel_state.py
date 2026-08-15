#!/usr/bin/env python3
"""Fuel state from drone imagery -- RGB vegetation indices plus thermal.

The question this answers is not "is something on fire" but "how much of this
ground is cured, dead fuel". That is the pre-fire signal, and it is where drone
imagery genuinely beats satellite: Sentinel-2 is 10 m per pixel, a drone at
100 m is centimetres, so a drone resolves individual dead shrubs and litter
that a satellite averages away.

What RGB can and cannot do
--------------------------
RGB-only vegetation indices are well established and need no NIR band, which
matters because it means a standard camera works:

    ExG    2G - R - B                     excess green
    VARI   (G - R) / (G + R - B)          visible atmospherically resistant
    GLI    (2G - R - B) / (2G + R + B)    green leaf index
    NGRDI  (G - R) / (G + R)              normalised green-red difference
    TGI    -0.5 * (190(R - G) - 120(R - B))   triangular greenness

They **classify** green versus cured/senescent vegetation well. They are **not**
a quantitative moisture measurement -- published work puts RGB indices against
soil moisture at around R^2 = 0.25, which is weak. So this module reports a
cured *fraction*, never a moisture percentage, and the docstring says so
because the distinction is the difference between a defensible claim and an
indefensible one.

Thermal is what supplies the moisture proxy RGB lacks: dry fuel has little
water to evaporate, so under the same insolation it runs hotter than moist
vegetation. The thermal channel is therefore combined as a *separate* signal
rather than averaged into the RGB indices.

References
----------
Stary et al., comparing RGB-based vegetation indices from UAV imagery
  https://agronomy.emu.ee/wp-content/uploads/2020/06/AR2020_Vol18No4_Stary.pdf
Limits of RGB-based vegetation indexes under canopy degradation
  https://www.sciepublish.com/article/pii/775
Spatial predictions of soil moisture using UAV and RGB sensors
  https://www.tandfonline.com/doi/full/10.1080/10106049.2025.2461523
"""

from __future__ import annotations

import numpy as np

# Green is decided on NGRDI = (G - R) / (G + R), not on an ExG cutoff.
#
# NGRDI has a physically meaningful zero: it crosses when red equals green.
# Photosynthesising vegetation reflects more green than red; senescent and
# cured material, bare peat and dry bracken all reflect more red than green.
# So the boundary falls out of the physics instead of being tuned, which
# matters when there is no labelled UK upland imagery to tune against.
#
# An ExG threshold was tried first and was wrong: cured grass (170,150,95)
# scored ExG +0.137 and classified as green, because G exceeds the mean of R
# and B even for straw. NGRDI puts the same surface at -0.062, correctly cured.
#
# The small positive margin keeps sensor noise on near-neutral surfaces (wet
# rock, pale soil) out of the green class.
GREEN_NGRDI_MIN = 0.02

# Pixels this dark or this blown out carry no usable colour information --
# deep shadow under canopy and specular highlights both produce meaningless
# index values, and including them quietly biases the cured fraction.
SHADOW_MAX = 0.06
HIGHLIGHT_MIN = 0.97


def _split(rgb: np.ndarray):
    """Return float R, G, B in 0..1 from an HxWx3 array of any integer depth."""
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("expected an HxWx3 RGB array, got %r" % (arr.shape,))
    arr = arr[:, :, :3].astype(np.float64)
    if arr.max() > 1.0:
        arr = arr / 255.0
    return arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]


def _safe(numerator, denominator):
    """Divide, returning 0 where the denominator vanishes rather than NaN."""
    out = np.zeros_like(numerator, dtype=np.float64)
    ok = np.abs(denominator) > 1e-9
    out[ok] = numerator[ok] / denominator[ok]
    return out


def indices(rgb: np.ndarray) -> dict:
    """All five RGB vegetation indices for an image.

    ExG is computed on **chromatic coordinates** (r+g+b normalised to 1), which
    is the original Woebbecke formulation. Computing it on raw channels makes it
    track overall brightness rather than colour, which is how straw ends up
    scoring as green.
    """
    r, g, b = _split(rgb)
    total = r + g + b
    rc, gc, bc = _safe(r, total), _safe(g, total), _safe(b, total)
    return {
        "exg": 2.0 * gc - rc - bc,
        "vari": _safe(g - r, g + r - b),
        "gli": _safe(2.0 * g - r - b, 2.0 * g + r + b),
        "ngrdi": _safe(g - r, g + r),
        # TGI is defined on raw digital numbers, not chromatic coordinates.
        "tgi": -0.5 * (190.0 * (r - g) - 120.0 * (r - b)),
    }


def valid_mask(rgb: np.ndarray) -> np.ndarray:
    """Pixels with usable colour: not deep shadow, not blown out."""
    r, g, b = _split(rgb)
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return (luma > SHADOW_MAX) & (luma < HIGHLIGHT_MIN)


def cured_fraction(rgb: np.ndarray,
                   threshold: float = GREEN_NGRDI_MIN) -> dict:
    """Fraction of usable pixels that are cured rather than green.

    This is a classification result, not a moisture measurement.
    """
    ind = indices(rgb)
    mask = valid_mask(rgb)
    usable = int(mask.sum())
    if usable == 0:
        return {"usable_px": 0, "cured_fraction": None,
                "note": "no usable pixels -- frame is all shadow or blown out"}

    green = (ind["ngrdi"] > threshold) & mask
    cured = mask & ~green
    return {
        "usable_px": usable,
        "total_px": int(mask.size),
        "usable_frac": round(usable / mask.size, 4),
        "cured_fraction": round(float(cured.sum()) / usable, 4),
        "mean_exg": round(float(ind["exg"][mask].mean()), 4),
        "mean_vari": round(float(ind["vari"][mask].mean()), 4),
        "mean_gli": round(float(ind["gli"][mask].mean()), 4),
        "mean_ngrdi": round(float(ind["ngrdi"][mask].mean()), 4),
        "mean_tgi": round(float(ind["tgi"][mask].mean()), 4),
        "method": ("NGRDI > %.3f classified as green; remainder cured. "
                   "NGRDI crosses zero where red equals green, which is the "
                   "physical green/senescent boundary" % threshold),
        "caveat": ("classification of green vs cured, NOT a moisture "
                   "measurement -- RGB indices correlate weakly with moisture "
                   "(R^2 ~ 0.25 in published work)"),
    }


def thermal_excess(thermal_c: np.ndarray, rgb: np.ndarray | None = None,
                   percentile: float = 90.0) -> dict:
    """How much hotter the scene runs than its own cool baseline.

    Dry fuel has little water to evaporate, so under the same sun it sits
    hotter than moist vegetation. The useful quantity is therefore a
    *differential* within the frame, not an absolute temperature -- absolute
    values move with air temperature, time of day and sensor calibration,
    none of which say anything about fuel.
    """
    t = np.asarray(thermal_c, dtype=np.float64)
    mask = valid_mask(rgb) if rgb is not None else np.ones(t.shape, dtype=bool)
    if mask.shape != t.shape:
        mask = np.ones(t.shape, dtype=bool)
    vals = t[mask]
    if vals.size == 0:
        return {"excess_c": None, "note": "no usable thermal pixels"}

    baseline = float(np.percentile(vals, 10.0))
    hot = float(np.percentile(vals, percentile))
    return {
        "baseline_c": round(baseline, 2),
        "hot_c": round(hot, 2),
        "excess_c": round(hot - baseline, 2),
        "mean_c": round(float(vals.mean()), 2),
        "method": ("p%.0f minus p10 within the frame; a differential, since "
                   "absolute temperature tracks weather and calibration rather "
                   "than fuel" % percentile),
    }


def assess(rgb: np.ndarray, thermal_c: np.ndarray | None = None) -> dict:
    """Combined fuel-state assessment for one frame."""
    result = {"rgb": cured_fraction(rgb)}
    if thermal_c is not None:
        result["thermal"] = thermal_excess(thermal_c, rgb)

    cured = result["rgb"].get("cured_fraction")
    if cured is None:
        result["fuel_state"] = None
        return result

    # Deliberately simple and legible: cured fraction leads, thermal excess
    # nudges. A learned model would need labelled UK upland data that does not
    # exist yet, and a fabricated one would be worse than an honest heuristic.
    score = cured
    if thermal_c is not None and result["thermal"].get("excess_c") is not None:
        excess = result["thermal"]["excess_c"]
        score = min(1.0, cured * (1.0 + min(max(excess - 5.0, 0.0), 15.0) / 30.0))

    result["fuel_state"] = {
        "score": round(float(score), 4),
        "basis": ("cured fraction, raised by up to 50% when the frame shows a "
                  "large thermal differential" if thermal_c is not None
                  else "cured fraction only, no thermal channel supplied"),
    }
    return result
