from __future__ import annotations

from pathlib import Path

import numpy as np
import tifffile


def disk(shape: tuple[int, int], center_yx: tuple[float, float], radius: float) -> np.ndarray:
    yy, xx = np.indices(shape)
    cy, cx = center_yx
    return (yy - cy) ** 2 + (xx - cx) ** 2 <= radius**2


def main() -> None:
    rng = np.random.default_rng(7)
    frames, channels, height, width = 20, 2, 96, 112
    data = np.zeros((frames, channels, height, width), dtype=np.float32)
    yy, xx = np.indices((height, width))
    background = 420 + 0.8 * xx + 0.45 * yy
    for t in range(frames):
        cy, cx = 48 + 0.15 * t, 36 + 0.75 * t
        cell = disk((height, width), (cy, cx), 12)
        nucleus = disk((height, width), (cy, cx), 8)
        data[t, 0] = background + rng.normal(0, 22, (height, width))
        data[t, 0][cell] += 800
        data[t, 0][nucleus] += 850

        response = 1.0 + 0.75 * np.exp(-((t - 11) / 3.0) ** 2)
        data[t, 1] = background + rng.normal(0, 18, (height, width))
        data[t, 1][cell] += 45
        for dy, dx, amplitude in [(-4, -3, 1300), (3, 4, 900), (1, -6, 700)]:
            spot = np.exp(-((yy - (cy + dy)) ** 2 + (xx - (cx + dx)) ** 2) / 3.0)
            data[t, 1] += amplitude * response * spot
    data = np.clip(data, 0, np.iinfo(np.uint16).max).astype(np.uint16)
    output = Path(__file__).with_name("demo.ome.tif")
    tifffile.imwrite(
        output,
        data,
        ome=True,
        photometric="minisblack",
        metadata={
            "axes": "TCYX",
            "PhysicalSizeX": 0.5,
            "PhysicalSizeXUnit": "µm",
            "PhysicalSizeY": 0.5,
            "PhysicalSizeYUnit": "µm",
            "TimeIncrement": 20.0,
            "TimeIncrementUnit": "s",
            "Channel": {"Name": ["cell", "organelle"]},
        },
    )
    print(output)


if __name__ == "__main__":
    main()

