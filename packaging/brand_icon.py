"""Render the same interlocking mark used by the desktop interface."""
from pathlib import Path

from PIL import Image, ImageDraw


def build_icon(directory: Path, system: str) -> Path:
    image = Image.new("RGBA", (1024, 1024))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((48, 48, 976, 976), radius=210, fill="#66e4ca")
    origin, size = 220, 584

    def polygon(points, color):
        draw.polygon([(origin + round(x * size), origin + round(y * size))
                      for x, y in points], fill=color)

    polygon([(0, 0), (.43, 0), (.43, .36), (.68, .36), (.68, .64),
             (.43, .64), (.43, 1), (0, 1)], "#132b35")
    polygon([(1, 0), (.52, 0), (.52, .27), (.77, .27), (.77, .73),
             (.52, .73), (.52, 1), (1, 1)], "#f3fbfb")
    if system == "Windows":
        path = directory / "RoleTenon.ico"
        image.save(path, sizes=[(size, size) for size in (16, 32, 48, 64, 128, 256)])
    else:
        path = directory / "RoleTenon.icns"
        image.save(path)
    return path
