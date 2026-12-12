"""Dual-theme palette tokens, Montserrat font loading, and dynamic QSS compilation."""

from __future__ import annotations

from dataclasses import dataclass

from downloader.config import get_app_data_dir, get_assets_dir, get_fonts_dir
from downloader.ui.glyphs import render_glyph_pixmap
from downloader.ui.qt import QApplication, QColor, QFontDatabase

_FONTS_LOADED = False
_BRAND_FONT_FAMILY = "Montserrat"
_RAW_QSS_CACHE: str | None = None
_COMPILED_QSS_CACHE: dict[tuple[str, str], str] = {}


def normalize_theme_mode(mode: str | None) -> str:
    return "light" if (mode or "").strip().lower() == "light" else "dark"


def shift_color_lightness(color_str: str, delta: float) -> str:
    """Return #RRGGBB with HSL lightness shifted by delta in [-1.0, 1.0]."""
    color = QColor(color_str)
    if not color.isValid():
        return color_str
    h, s, l, a = color.getHslF()
    if h < 0.0:
        h = 0.0
        s = 0.0
    new_l = max(0.0, min(1.0, l + float(delta)))
    return QColor.fromHslF(h, s, new_l, a).name(QColor.NameFormat.HexRgb)


def compute_pill_hover_color(unhovered_hex: str, mode: str, delta: float = 0.05) -> str:
    """Compute hovered pill color so unhovered is 5% darker (dark) or 5% lighter (light)."""
    step = abs(float(delta))
    signed_delta = step if normalize_theme_mode(mode) == "dark" else -step
    return shift_color_lightness(unhovered_hex, signed_delta)


def compute_unhovered_pill_color(hovered_hex: str, mode: str, delta: float = 0.05) -> str:
    """Compute unhovered pill color 5% darker (dark) or 5% lighter (light) than hovered."""
    step = abs(float(delta))
    signed_delta = -step if normalize_theme_mode(mode) == "dark" else step
    return shift_color_lightness(hovered_hex, signed_delta)


@dataclass(frozen=True)
class ThemeTokens:
    """Semantic palette tokens tuned around the v3.0 dual-mode palette."""

    mode: str
    bg_main: str
    bg_titlebar: str
    border_titlebar: str
    bg_titlebar_hover: str
    bg_titlebar_close_hover: str
    bg_surface: str
    bg_input: str
    border_input: str
    bg_button: str
    bg_button_hover: str
    bg_elevated: str
    bg_hover: str
    bg_download_box: str
    border_download_box: str
    pill_track_bg: str
    pill_track_border: str
    pill_thumb_bg: str
    brand_text: str
    text_primary: str
    text_secondary: str
    text_muted: str
    text_disabled: str
    border_subtle: str
    border_focus: str
    accent_primary: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    accent_soft_bg: str
    accent_pill_bg: str
    accent_pill_hover: str
    accent_pill_border: str
    danger_text: str
    danger_soft_bg: str
    danger_pill_bg: str
    danger_pill_hover: str
    danger_pill_border: str
    progress_bg: str
    progress_paused: str
    progress_failed: str
    progress_processing: str
    status_queued: str
    status_preparing: str
    status_downloading: str
    status_processing: str
    status_paused: str
    status_completed: str
    status_failed: str
    status_canceled: str


DARK_THEME = ThemeTokens(
    mode="dark",
    bg_main="#000000",
    bg_titlebar="#2b2a2a",
    border_titlebar="#444146",
    bg_titlebar_hover="#3f3d3e",
    bg_titlebar_close_hover="#c42b1c",
    bg_surface="#1a1a1a",
    bg_input="#242424",
    border_input="#333333",
    bg_button="#3d3b3c",
    bg_button_hover="#4a4849",
    bg_elevated="#2d2d2d",
    bg_hover="#373737",
    bg_download_box="#1a1a1a",
    border_download_box="#1a1a1a",
    pill_track_bg="#1a1a1a",
    pill_track_border="#1a1a1a",
    pill_thumb_bg="#2d2d2d",
    brand_text="#c1b9b9",
    text_primary="#f9fbf2",
    text_secondary="#e2dfd7",
    text_muted="#7a7a7a",
    text_disabled="#575757",
    border_subtle="#1a1a1a",
    border_focus="#fdfdfe",
    accent_primary="#fdfdfe",
    accent_hover="#ffffff",
    accent_pressed="#e5e5f2",
    accent_text="#231e29",
    accent_soft_bg="rgba(253, 253, 254, 0.16)",
    accent_pill_bg="#3a3a3a",
    accent_pill_hover="#474747",
    accent_pill_border="#5e5e5e",
    danger_text="#f16565",
    danger_soft_bg="rgba(241, 101, 101, 0.14)",
    danger_pill_bg="#382525",
    danger_pill_hover="#472f2f",
    danger_pill_border="#562f2f",
    progress_bg="#000000",
    progress_paused="#404040",
    progress_failed="#e9aaaa",
    progress_processing="#ffffff",
    status_queued="#9a879d",
    status_preparing="#b8a7bb",
    status_downloading="#dbdbdb",
    status_processing="#ffffff",
    status_paused="#4f4f4f",
    status_completed="#ccffdf",
    status_failed="#f16565",
    status_canceled="#9a879d",
)

LIGHT_THEME = ThemeTokens(
    mode="light",
    bg_main="#f7f7f7",
    bg_titlebar="#ebebeb",
    border_titlebar="#e0d6ce",
    bg_titlebar_hover="#e1e1e1",
    bg_titlebar_close_hover="#c42b1c",
    bg_surface="#ffffff",
    bg_input="#f2f2f2",
    border_input="#e2e2e2",
    bg_button="#f5f5f5",
    bg_button_hover="#e8e8e8",
    bg_elevated="#e3e3e3",
    bg_hover="#d9d9d9",
    bg_download_box="#ffffff",
    border_download_box="#ffffff",
    pill_track_bg="#ffffff",
    pill_track_border="#f5f5f5",
    pill_thumb_bg="#ffffff",
    brand_text="#0a0a0a",
    text_primary="#191d1e",
    text_secondary="#3f3f3f",
    text_muted="#85756c",
    text_disabled="#b5a79e",
    border_subtle="#f5f5f5",
    border_focus="#949494",
    accent_primary="#d37373",
    accent_hover="#bababa",
    accent_pressed="#c74c4c",
    accent_text="#ffffff",
    accent_soft_bg="rgba(211, 115, 115, 0.14)",
    accent_pill_bg="#faf0f0",
    accent_pill_hover="#b5b5b5",
    accent_pill_border="#f3d8d8",
    danger_text="#dc2626",
    danger_soft_bg="rgba(220, 38, 38, 0.12)",
    danger_pill_bg="#f8e4e4",
    danger_pill_hover="#f3d0d0",
    danger_pill_border="#eec8c8",
    progress_bg="#f5f5f5",
    progress_paused="#b8b8b8",
    progress_failed="#dc2626",
    progress_processing="#32ae58",
    status_queued="#7d6d64",
    status_preparing="#cc4b38",
    status_downloading="#d37373",
    status_processing="#32ae58",
    status_paused="#b0b0b0",
    status_completed="#01a73e",
    status_failed="#dc2626",
    status_canceled="#7d6d64",
)


def get_theme_tokens(mode: str | None = "dark") -> ThemeTokens:
    """Return ThemeTokens for 'dark' or 'light' mode."""
    return LIGHT_THEME if normalize_theme_mode(mode) == "light" else DARK_THEME


def load_custom_fonts() -> str:
    """Register bundled Montserrat fonts with Qt's font database and return family name."""
    global _FONTS_LOADED, _BRAND_FONT_FAMILY
    if _FONTS_LOADED:
        return _BRAND_FONT_FAMILY

    fonts_dir = get_fonts_dir()
    for font_name in ("Montserrat-Black.ttf", "Montserrat-Medium.ttf"):
        font_path = fonts_dir / font_name
        if font_path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(font_path))
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families and "Montserrat" in families:
                    _BRAND_FONT_FAMILY = "Montserrat"
                elif families:
                    _BRAND_FONT_FAMILY = families[0]
                _FONTS_LOADED = True
    return _BRAND_FONT_FAMILY


def _ensure_theme_icon_assets(tokens: ThemeTokens) -> tuple[str, str]:
    """Generate theme-tinted chevron and check PNGs once in writable app data directory."""
    icon_dir = get_app_data_dir() / "theme_cache"
    icon_dir.mkdir(parents=True, exist_ok=True)

    chevron_path = icon_dir / f"chevron_{tokens.mode}.png"
    check_path = icon_dir / f"check_{tokens.mode}.png"

    try:
        if not chevron_path.is_file():
            render_glyph_pixmap("chevron_down", tokens.text_muted, 12).save(str(chevron_path), "PNG")
        if not check_path.is_file():
            render_glyph_pixmap("check", tokens.accent_text, 12).save(str(check_path), "PNG")
    except Exception:
        pass

    return chevron_path.resolve().as_posix(), check_path.resolve().as_posix()


def _get_raw_stylesheet() -> str:
    global _RAW_QSS_CACHE
    if _RAW_QSS_CACHE is not None:
        return _RAW_QSS_CACHE
    qss_path = get_assets_dir() / "theme.qss"
    if not qss_path.is_file():
        return ""
    _RAW_QSS_CACHE = qss_path.read_text(encoding="utf-8")
    return _RAW_QSS_CACHE


def compile_stylesheet(mode: str | None = "dark") -> str:
    """Compile assets/theme.qss with semantic palette tokens for the selected mode (cached)."""
    tokens = get_theme_tokens(mode)
    cache_key = (tokens.mode, str(get_app_data_dir()))
    cached = _COMPILED_QSS_CACHE.get(cache_key)
    if cached is not None:
        return cached

    raw = _get_raw_stylesheet()
    if not raw:
        return ""

    chevron_uri, check_uri = _ensure_theme_icon_assets(tokens)
    replacements = {
        "{ASSETS}": get_assets_dir().resolve().as_posix(),
        "{CHEVRON_ICON}": chevron_uri,
        "{CHECK_ICON}": check_uri,
        "{BRAND_FONT}": load_custom_fonts(),
        "{BG_MAIN}": tokens.bg_main,
        "{BG_TITLEBAR}": tokens.bg_titlebar,
        "{BORDER_TITLEBAR}": tokens.border_titlebar,
        "{BG_TITLEBAR_HOVER}": tokens.bg_titlebar_hover,
        "{BG_TITLEBAR_CLOSE_HOVER}": tokens.bg_titlebar_close_hover,
        "{BG_SURFACE}": tokens.bg_surface,
        "{BG_INPUT}": tokens.bg_input,
        "{BORDER_INPUT}": tokens.border_input,
        "{BG_BUTTON}": tokens.bg_button,
        "{BG_BUTTON_HOVER}": tokens.bg_button_hover,
        "{BG_ELEVATED}": tokens.bg_elevated,
        "{BG_HOVER}": tokens.bg_hover,
        "{BG_DOWNLOAD_BOX}": tokens.bg_download_box,
        "{BORDER_DOWNLOAD_BOX}": tokens.border_download_box,
        "{PILL_TRACK_BG}": tokens.pill_track_bg,
        "{PILL_TRACK_BORDER}": tokens.pill_track_border,
        "{PILL_THUMB_BG}": tokens.pill_thumb_bg,
        "{BRAND_TEXT}": tokens.brand_text,
        "{TEXT_PRIMARY}": tokens.text_primary,
        "{TEXT_SECONDARY}": tokens.text_secondary,
        "{TEXT_MUTED}": tokens.text_muted,
        "{TEXT_DISABLED}": tokens.text_disabled,
        "{BORDER_SUBTLE}": tokens.border_subtle,
        "{BORDER_FOCUS}": tokens.border_focus,
        "{ACCENT_PRIMARY}": tokens.accent_primary,
        "{ACCENT_HOVER}": tokens.accent_hover,
        "{ACCENT_PRESSED}": tokens.accent_pressed,
        "{ACCENT_TEXT}": tokens.accent_text,
        "{ACCENT_SOFT_BG}": tokens.accent_soft_bg,
        "{ACCENT_PILL_BG}": tokens.accent_pill_bg,
        "{ACCENT_PILL_HOVER}": tokens.accent_pill_hover,
        "{ACCENT_PILL_BORDER}": tokens.accent_pill_border,
        "{DANGER_TEXT}": tokens.danger_text,
        "{DANGER_SOFT_BG}": tokens.danger_soft_bg,
        "{DANGER_PILL_BG}": tokens.danger_pill_bg,
        "{DANGER_PILL_HOVER}": tokens.danger_pill_hover,
        "{DANGER_PILL_BORDER}": tokens.danger_pill_border,
        "{PROGRESS_BG}": tokens.progress_bg,
        "{PROGRESS_PAUSED}": tokens.progress_paused,
        "{PROGRESS_FAILED}": tokens.progress_failed,
        "{PROGRESS_PROCESSING}": tokens.progress_processing,
    }
    compiled = raw
    for placeholder, val in replacements.items():
        compiled = compiled.replace(placeholder, val)
    _COMPILED_QSS_CACHE[cache_key] = compiled
    return compiled


def apply_theme(app: QApplication, mode: str | None = "dark") -> ThemeTokens:
    """Load custom fonts and apply compiled stylesheet for 'dark' or 'light' mode."""
    load_custom_fonts()
    tokens = get_theme_tokens(mode)
    qss = compile_stylesheet(tokens.mode)
    if qss and app.property("_activeThemeQss") != qss:
        app.setStyleSheet(qss)
        app.setProperty("_activeThemeQss", qss)
    return tokens
