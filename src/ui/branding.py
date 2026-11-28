"""
ui/branding.py — QuickOTP Brand Identity & Programmatic Vector-Quality Icon Renderer
===================================================================================
Color Palette:
  - Deep Charcoal / Slate Black: #111827, #1F2937
  - Teal / Aqua Accent:          #14B8A6, #2DD4BF
"""

from __future__ import annotations
import io
import logging
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

APP_NAME = "QuickOTP"

# Brand color palette
CHARCOAL_DARK = "#111827"
CHARCOAL_SLATE = "#1F2937"
SLATE_BORDER = "#374151"
TEAL_PRIMARY = "#14B8A6"
AQUA_BRIGHT = "#2DD4BF"
TEXT_PRIMARY = "#F9FAFB"
TEXT_SECONDARY = "#9CA3AF"
AMBER_PAUSED = "#F59E0B"
RED_DISCONNECTED = "#F87171"

PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent))
ICONS_DIR = PROJECT_ROOT / "assets" / "icons"
APP_ICON_ICO = ICONS_DIR / "app_icon.ico"
APP_LOGO_PNG = ICONS_DIR / "quickotp_logo.png"

_CACHED_FAVICON_BYTES: Optional[bytes] = None


def render_quickotp_image(
    size: int = 256,
    paused: bool = False,
    connected: bool = True,
):
    """
    Render the minimalist QuickOTP logo (Shield + integrated Lightning/Pulse motif)
    at 4x supersampling and downsample with LANCZOS for crisp edges at any size
    (16px, 32px, 48px, 64px, 256px).
    """
    from PIL import Image, ImageDraw

    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if not connected:
        base_fill = "#1F2937"
        inner_fill = "#111827"
        rim_color = "#6B7280"
        bolt_main = "#9CA3AF"
        bolt_highlight = "#D1D5DB"
    elif paused:
        base_fill = "#1F2937"
        inner_fill = "#111827"
        rim_color = "#6B7280"
        bolt_main = "#5EEAD4"
        bolt_highlight = "#99F6E4"
    else:
        base_fill = CHARCOAL_DARK
        inner_fill = CHARCOAL_SLATE
        rim_color = TEAL_PRIMARY
        bolt_main = TEAL_PRIMARY
        bolt_highlight = AQUA_BRIGHT

    # --- Rounded Shield Silhouette (normalized 0..1 coordinates) ---
    def pt(nx: float, ny: float) -> tuple[float, float]:
        return (nx * s, ny * s)

    rim_shield = [
        pt(0.50, 0.04),
        pt(0.89, 0.16),
        pt(0.89, 0.48),
        pt(0.84, 0.67),
        pt(0.72, 0.82),
        pt(0.50, 0.96),
        pt(0.28, 0.82),
        pt(0.16, 0.67),
        pt(0.11, 0.48),
        pt(0.11, 0.16),
    ]
    outer_shield = [
        pt(0.50, 0.095),
        pt(0.84, 0.20),
        pt(0.84, 0.48),
        pt(0.79, 0.65),
        pt(0.68, 0.78),
        pt(0.50, 0.905),
        pt(0.32, 0.78),
        pt(0.21, 0.65),
        pt(0.16, 0.48),
        pt(0.16, 0.20),
    ]
    inner_shield = [
        pt(0.50, 0.135),
        pt(0.79, 0.23),
        pt(0.79, 0.48),
        pt(0.75, 0.62),
        pt(0.65, 0.74),
        pt(0.50, 0.855),
        pt(0.35, 0.74),
        pt(0.25, 0.62),
        pt(0.21, 0.48),
        pt(0.21, 0.23),
    ]

    draw.polygon(rim_shield, fill=rim_color)
    draw.polygon(outer_shield, fill=base_fill)
    draw.polygon(inner_shield, fill=inner_fill)

    # --- Integrated Keyhole / Pulse Lightning Motif ---
    # Sleek, crisp lightning bolt centered inside the shield
    bolt_outer = [
        pt(0.56, 0.23),
        pt(0.34, 0.52),
        pt(0.49, 0.52),
        pt(0.42, 0.77),
        pt(0.67, 0.46),
        pt(0.52, 0.46),
    ]
    draw.polygon(bolt_outer, fill=bolt_main)

    # Crisp aqua inner highlight facet on the upper half of the bolt
    bolt_top_facet = [
        pt(0.56, 0.23),
        pt(0.34, 0.52),
        pt(0.49, 0.52),
        pt(0.52, 0.46),
        pt(0.67, 0.46),
    ]
    draw.polygon(bolt_top_facet, fill=bolt_highlight)

    # Small status badge in bottom-right corner when paused or disconnected
    if paused:
        bx0, by0, bx1, by1 = int(s * 0.58), int(s * 0.58), int(s * 0.96), int(s * 0.96)
        draw.ellipse([bx0, by0, bx1, by1], fill=AMBER_PAUSED, outline=CHARCOAL_DARK, width=max(2, int(s * 0.03)))
        bar_w = max(2, int(s * 0.055))
        bar_h = int(s * 0.18)
        cy = (by0 + by1) // 2
        cx = (bx0 + bx1) // 2
        gap = max(2, int(s * 0.045))
        draw.rectangle([cx - gap - bar_w, cy - bar_h // 2, cx - gap, cy + bar_h // 2], fill="white")
        draw.rectangle([cx + gap, cy - bar_h // 2, cx + gap + bar_w, cy + bar_h // 2], fill="white")
    elif not connected:
        bx0, by0, bx1, by1 = int(s * 0.62), int(s * 0.62), int(s * 0.94), int(s * 0.94)
        draw.ellipse([bx0, by0, bx1, by1], fill=RED_DISCONNECTED, outline=CHARCOAL_DARK, width=max(2, int(s * 0.03)))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_icon_assets() -> tuple[Path, Path]:
    """
    Generate and save:
      - assets/icons/app_icon.ico (16x16, 32x32, 48x48, 256x256)
      - assets/icons/quickotp_logo.png (256x256 preview)
    """
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    sizes = [16, 32, 48, 256]
    # Render each size individually for maximum sharpness, then save multi-size ICO
    base_256 = render_quickotp_image(size=256, paused=False, connected=True)
    base_256.save(APP_LOGO_PNG, format="PNG")
    base_256.save(
        APP_ICON_ICO,
        format="ICO",
        sizes=[(sz, sz) for sz in sizes],
    )
    logger.info("Generated QuickOTP icons: %s, %s", APP_ICON_ICO, APP_LOGO_PNG)
    return APP_ICON_ICO, APP_LOGO_PNG


def get_favicon_png_bytes() -> bytes:
    """Return cached 32x32 PNG bytes of the QuickOTP icon for the local OAuth server."""
    global _CACHED_FAVICON_BYTES
    if _CACHED_FAVICON_BYTES is not None:
        return _CACHED_FAVICON_BYTES
    img = render_quickotp_image(size=32, paused=False, connected=True)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    _CACHED_FAVICON_BYTES = buf.getvalue()
    return _CACHED_FAVICON_BYTES


def set_windows_app_user_model_id(app_id: str = "QuickOTP.Desktop.App") -> bool:
    """
    Set explicit Windows AppUserModelID so the taskbar displays QuickOTP's
    own icon and groups windows properly instead of showing a generic Python icon.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        rc = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return rc == 0
    except Exception as exc:
        logger.debug("Could not set Windows AppUserModelID: %s", exc)
        return False


def apply_window_icon(window, is_root: bool = False) -> None:
    """
    Apply both multi-size .ico (`iconbitmap`) and high-DPI PNG (`iconphoto`)
    so the custom QuickOTP Shield icon renders sharply on Windows Taskbar,
    Alt+Tab, and window titlebars (including frozen QuickOTP.exe builds).
    """
    try:
        if APP_ICON_ICO.exists():
            if is_root:
                window.iconbitmap(default=str(APP_ICON_ICO))
            else:
                window.iconbitmap(str(APP_ICON_ICO))
    except Exception:
        pass
    try:
        from PIL import ImageTk
        photo = ImageTk.PhotoImage(render_quickotp_image(size=64, paused=False, connected=True))
        window._quickotp_icon_photo = photo  # Keep strong reference against GC
        window.iconphoto(True, photo)
    except Exception:
        pass
    return _CACHED_FAVICON_BYTES
