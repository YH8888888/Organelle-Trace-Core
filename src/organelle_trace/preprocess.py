from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from .data import ImageData, PreprocessResult
from .exceptions import ConfigurationError


def estimate_translation(reference: np.ndarray, moving: np.ndarray) -> tuple[float, float]:
    """Estimate the integer shift needed to align ``moving`` to ``reference``."""

    ref = np.nan_to_num(reference.astype(np.float32) - np.nanmean(reference))
    mov = np.nan_to_num(moving.astype(np.float32) - np.nanmean(moving))
    product = np.fft.fft2(ref) * np.conj(np.fft.fft2(mov))
    magnitude = np.abs(product)
    product /= np.where(magnitude == 0, 1.0, magnitude)
    correlation = np.abs(np.fft.ifft2(product))
    peak = np.unravel_index(np.argmax(correlation), correlation.shape)
    shift = np.asarray(peak, dtype=float)
    midpoint = np.asarray(correlation.shape) // 2
    shift[shift > midpoint] -= np.asarray(correlation.shape)[shift > midpoint]
    return float(shift[0]), float(shift[1])


def _register(data: np.ndarray, channel: int, max_shift_px: float) -> tuple[np.ndarray, np.ndarray]:
    registered = data.astype(np.float32, copy=True)
    frames = registered[:, channel, 0]
    shifts = np.zeros((frames.shape[0], 2), dtype=np.float32)
    reference = frames[0]
    for t in range(1, frames.shape[0]):
        shift = np.asarray(estimate_translation(reference, frames[t]), dtype=np.float32)
        norm = float(np.linalg.norm(shift))
        if norm > max_shift_px:
            shift[:] = 0
        shifts[t] = shift
        for c in range(registered.shape[1]):
            registered[t, c, 0] = ndi.shift(
                registered[t, c, 0],
                shift=tuple(shift),
                order=1,
                mode="nearest",
                prefilter=False,
            )
    return registered, shifts


def _rolling_ball_frame(frame: np.ndarray, radius_px: float) -> np.ndarray:
    """Estimate bright-object background with a rolling-ball opening.

    Large radii used to be evaluated on a grid of about 12 px and then barely
    blurred. On a smooth illumination field that stair-step becomes concentric
    rings, and Cellpose treats the rings as structure while faint cells drop
    out. The working grid now keeps the ball near 40 px, with an anti-alias
    filter before decimation and a blur on the scale of that grid afterwards.
    """

    radius = max(1, int(round(float(radius_px))))
    shrink = max(1, int(np.ceil(radius / 40)))
    work = np.asarray(frame, dtype=np.float32)
    if shrink > 1:
        work = ndi.gaussian_filter(work, sigma=0.5 * shrink, mode="nearest")
    small = work[::shrink, ::shrink] if shrink > 1 else work
    small_radius = max(1, int(round(radius / shrink)))
    yy, xx = np.ogrid[-small_radius : small_radius + 1, -small_radius : small_radius + 1]
    footprint = xx * xx + yy * yy <= small_radius * small_radius
    opened = ndi.grey_opening(small, footprint=footprint, mode="nearest")
    if shrink == 1:
        background = opened
    else:
        zoom = (frame.shape[0] / opened.shape[0], frame.shape[1] / opened.shape[1])
        background = ndi.zoom(opened, zoom=zoom, order=1, prefilter=False)
        background = background[: frame.shape[0], : frame.shape[1]]
        if background.shape != frame.shape:
            background = np.pad(
                background,
                (
                    (0, frame.shape[0] - background.shape[0]),
                    (0, frame.shape[1] - background.shape[1]),
                ),
                mode="edge",
            )
        background = ndi.gaussian_filter(background, sigma=float(shrink), mode="nearest")
    return np.minimum(background, frame).astype(np.float32, copy=False)


def estimate_background(
    data: np.ndarray,
    method: str,
    sigma_px: float,
    radius_px: float = 50.0,
) -> np.ndarray:
    if method == "none":
        return np.zeros_like(data, dtype=np.float32)
    if method == "global_median":
        medians = np.nanmedian(data, axis=(-2, -1), keepdims=True)
        return np.broadcast_to(medians, data.shape).astype(np.float32, copy=True)
    if method == "gaussian":
        if sigma_px <= 0:
            raise ConfigurationError("background.sigma_px must be positive")
        return ndi.gaussian_filter(
            data.astype(np.float32), sigma=(0, 0, 0, sigma_px, sigma_px), mode="nearest"
        )
    if method == "rolling_ball":
        if radius_px <= 0:
            raise ConfigurationError("background.radius_px must be positive")
        result = np.empty(data.shape, dtype=np.float32)
        for t in range(data.shape[0]):
            for c in range(data.shape[1]):
                for z in range(data.shape[2]):
                    result[t, c, z] = _rolling_ball_frame(
                        data[t, c, z].astype(np.float32, copy=False), radius_px
                    )
        return result
    raise ConfigurationError(
        f"Unsupported background method {method!r}; use none, global_median, "
        "gaussian, or rolling_ball"
    )


def preprocess(image: ImageData, config: dict) -> PreprocessResult:
    raw = image.data.astype(np.float32, copy=True)
    cell_channel = int(config["channels"]["cell"])
    if cell_channel >= raw.shape[1]:
        raise ConfigurationError(
            f"Cell channel {cell_channel} does not exist; image has {raw.shape[1]} channels"
        )
    organelle_channel = int(config["channels"]["organelle"])
    if organelle_channel >= raw.shape[1]:
        raise ConfigurationError(
            f"Organelle channel {organelle_channel} does not exist; image has {raw.shape[1]} channels"
        )

    drift = config["preprocess"]["drift_correction"]
    if drift.get("enabled"):
        registered, shifts = _register(raw, cell_channel, float(drift["max_shift_px"]))
    else:
        registered = raw
        shifts = np.zeros((raw.shape[0], 2), dtype=np.float32)

    background_config = config["preprocess"]["background"]
    background = estimate_background(
        registered,
        method=str(background_config.get("method", "gaussian")),
        sigma_px=float(background_config.get("sigma_px", 25.0)),
        radius_px=float(background_config.get("radius_px", 50.0)),
    )
    measurement = registered - background

    if bool(config["preprocess"].get("segmentation_use_background_corrected", True)):
        segmentation_view = measurement[:, cell_channel, 0].copy()
        segmentation_view = np.maximum(segmentation_view, 0.0)
    else:
        segmentation_view = registered[:, cell_channel, 0].copy()
    sigma = float(config["preprocess"].get("segmentation_gaussian_sigma_px", 0.0))
    if sigma > 0:
        segmentation_view = ndi.gaussian_filter(
            segmentation_view, sigma=(0, sigma, sigma), mode="nearest"
        )

    return PreprocessResult(
        measurement=measurement,
        raw_registered=registered,
        segmentation_view=segmentation_view,
        background=background,
        shifts_yx=shifts,
    )
