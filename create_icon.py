"""
Build the Sentrix window / taskbar / desktop-shortcut icons from the logo artwork.

    desktop/assets/sentrix_emblem.png  ->  sentrix_icon.png (256 px) + sentrix_icon.ico (16-256 px)

Replace the emblem PNG with a new version of the logo mark and run this again to update the icons.
"""

import os

from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
EMBLEM = os.path.join(ROOT, "desktop", "assets", "sentrix_emblem.png")
ICON_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def create_sentrix_icon(output_ico="sentrix_icon.ico", output_png="sentrix_icon.png"):
    mark = Image.open(EMBLEM).convert("RGBA")
    frames = [mark if mark.size == (size, size) else mark.resize((size, size), Image.Resampling.LANCZOS)
              for size in ICON_SIZES]

    # Save PNG
    frames[-1].save(output_png, format="PNG")

    # Generate multi-resolution ICO (each size resampled from the full mark)
    frames[-1].save(output_ico, format="ICO", sizes=[(size, size) for size in ICON_SIZES],
                    append_images=frames[:-1])
    print(f"Created icons: {output_ico} and {output_png}")


if __name__ == "__main__":
    create_sentrix_icon()
