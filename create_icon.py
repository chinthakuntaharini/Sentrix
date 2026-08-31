from PIL import Image, ImageDraw
import os

def create_sentrix_icon(output_ico="sentrix_icon.ico", output_png="sentrix_icon.png"):
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Background rounded rectangle / shield gradient
    # Deep slate-navy background: #0f172a to #1e293b
    margin = 12
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=44,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 255),
        width=6
    )

    # Inner subtle glow rectangle
    draw.rounded_rectangle(
        [margin + 12, margin + 12, size - margin - 12, size - margin - 12],
        radius=36,
        fill=(30, 41, 59, 255),
        outline=(14, 165, 233, 160),
        width=3
    )

    # Center stylized Camera Lens / Aperture / HUD
    cx, cy = size // 2, size // 2 - 12
    r_outer = 64
    draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
                 outline=(56, 189, 248, 255), width=5)

    r_mid = 46
    draw.ellipse([cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid],
                 fill=(15, 23, 42, 255), outline=(16, 185, 129, 255), width=4)

    r_inner = 24
    draw.ellipse([cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner],
                 fill=(56, 189, 248, 255), outline=(255, 255, 255, 255), width=3)

    # HUD crosshairs / corner brackets
    bracket_offset = 78
    bracket_len = 18
    # TL
    draw.line([cx - bracket_offset, cy - bracket_offset, cx - bracket_offset + bracket_len, cy - bracket_offset], fill=(56, 189, 248, 255), width=4)
    draw.line([cx - bracket_offset, cy - bracket_offset, cx - bracket_offset, cy - bracket_offset + bracket_len], fill=(56, 189, 248, 255), width=4)
    # TR
    draw.line([cx + bracket_offset, cy - bracket_offset, cx + bracket_offset - bracket_len, cy - bracket_offset], fill=(56, 189, 248, 255), width=4)
    draw.line([cx + bracket_offset, cy - bracket_offset, cx + bracket_offset, cy - bracket_offset + bracket_len], fill=(56, 189, 248, 255), width=4)
    # BL
    draw.line([cx - bracket_offset, cy + bracket_offset, cx - bracket_offset + bracket_len, cy + bracket_offset], fill=(56, 189, 248, 255), width=4)
    draw.line([cx - bracket_offset, cy + bracket_offset, cx - bracket_offset, cy - bracket_offset + bracket_len], fill=(56, 189, 248, 255), width=4)
    # BR
    draw.line([cx + bracket_offset, cy + bracket_offset, cx + bracket_offset - bracket_len, cy + bracket_offset], fill=(56, 189, 248, 255), width=4)
    draw.line([cx + bracket_offset, cy + bracket_offset, cx + bracket_offset, cy + bracket_offset - bracket_len], fill=(56, 189, 248, 255), width=4)

    # Plate badge at the bottom
    badge_w, badge_h = 160, 36
    bx1 = cx - badge_w // 2
    by1 = size - margin - 52
    bx2 = bx1 + badge_w
    by2 = by1 + badge_h
    draw.rounded_rectangle([bx1, by1, bx2, by2], radius=8, fill=(255, 255, 255, 255), outline=(16, 185, 129, 255), width=3)
    
    # Draw IND band in badge
    draw.rectangle([bx1 + 2, by1 + 2, bx1 + 24, by2 - 2], fill=(14, 116, 144, 255))
    draw.ellipse([bx1 + 8, by1 + 10, bx1 + 18, by1 + 20], fill=(255, 255, 255, 255))

    # Save PNG
    img.save(output_png, format="PNG")

    # Generate multi-resolution ICO
    icon_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(output_ico, format="ICO", sizes=icon_sizes)
    print(f"Created icons: {output_ico} and {output_png}")

if __name__ == "__main__":
    create_sentrix_icon()
