"""Export the app's static icon files from its SVG artwork.

The artwork is assets/app_icon.svg (and assets/app_icon_small.svg for 32 px
and under). At run time ui/app_icon.py redraws it in the user's accent and
background; the files written here are what Windows reads by itself (the
.exe's icon, Start menu shortcuts), so they carry the default colours.

Usage from the repo root:
  py tools/make_icon.py                     # assets/app_icon.png (512) + assets/app_icon.ico
  py tools/make_icon.py --accent "#7fc8f8" --ground "#101820" --out-dir somewhere
"""

import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QBuffer, QIODevice  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui import app_icon  # noqa: E402
from ui import theme as t  # noqa: E402

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
PNG_SIZE = 512


def _png_bytes(img):
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_icons(out_dir, accent=t.DEFAULT_ACCENT, ground=t.DEFAULT_GROUND):
    """Write app_icon.png and a multi-size app_icon.ico into out_dir."""
    from PIL import Image

    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, "app_icon.png")
    app_icon.image(PNG_SIZE, accent, ground).save(png_path, "PNG")

    # Each ico frame is rendered at its own size (the small artwork at 32 px
    # and under), not scaled down from the 256 px one.
    frames = [Image.open(io.BytesIO(_png_bytes(app_icon.image(px, accent, ground)))).convert("RGBA")
              for px in ICO_SIZES]
    ico_path = os.path.join(out_dir, "app_icon.ico")
    frames[-1].save(ico_path, format="ICO", sizes=[(px, px) for px in ICO_SIZES],
                    append_images=frames[:-1])
    return png_path, ico_path


_QAPP = None  # module level so the QApplication outlives main()


def main(argv=None):
    global _QAPP
    parser = argparse.ArgumentParser(description="Export the app icon's .png and .ico.")
    parser.add_argument("--accent", default=t.DEFAULT_ACCENT)
    parser.add_argument("--ground", default=t.DEFAULT_GROUND, help="page background")
    parser.add_argument("--out-dir", default=None, help="defaults to assets/")
    args = parser.parse_args(argv)

    _QAPP = QApplication.instance() or QApplication(sys.argv[:1])
    out_dir = args.out_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                           "assets")
    png_path, ico_path = write_icons(out_dir, args.accent, args.ground)
    print("wrote", png_path)
    print("wrote", ico_path, "sizes:", list(ICO_SIZES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
