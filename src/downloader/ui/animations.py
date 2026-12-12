"""Fluid Qt6 UI micro-animations, pill button hover fade-in, and SmoothProgressBar."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Callable

from downloader.ui.qt import (
    QColor,
    QEasingCurve,
    QEvent,
    QGraphicsOpacityEffect,
    QObject,
    QParallelAnimationGroup,
    QProgressBar,
    QPropertyAnimation,
    QPushButton,
    QTimer,
    QVariantAnimation,
    QWidget,
)
from downloader.ui.theme import get_theme_tokens

_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)",
    re.IGNORECASE,
)


class SmoothProgressBar(QProgressBar):
    """Progress bar that smoothly interpolates value updates when visible."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRange(0, 100)
        self._target_value = 0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_tick)

    def _on_anim_tick(self, value: object) -> None:
        try:
            super().setValue(int(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            pass

    def target_value(self) -> int:
        return self._target_value

    def set_smooth_value(self, pct: float, *, animate: bool = True) -> None:
        """Update progress target, animating smoothly when visible."""
        clamped = max(0, min(100, int(round(pct))))
        self._target_value = clamped

        if not animate or not self.isVisible() or abs(clamped - self.value()) <= 1:
            self._anim.stop()
            super().setValue(clamped)
            return

        self._anim.stop()
        self._anim.setStartValue(self.value())
        self._anim.setEndValue(clamped)
        self._anim.start()


def animate_fade_in(widget: QWidget, duration_ms: int = 180) -> QPropertyAnimation | None:
    """Fade a widget from transparent to opaque when visible on screen."""
    if not widget.isVisible():
        return None

    prev = getattr(widget, "_enter_anim", None)
    if prev is not None:
        try:
            prev.stop()
        except RuntimeError:
            pass

    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration_ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        try:
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass

    anim.finished.connect(_cleanup)
    widget._enter_anim = anim  # type: ignore[attr-defined]
    anim.start()
    return anim


def animate_card_remove(
    widget: QWidget,
    on_finished: Callable[[], None],
    duration_ms: int = 150,
) -> None:
    """Fade out and collapse height smoothly before invoking on_finished."""
    if not widget.isVisible():
        on_finished()
        return

    if getattr(widget, "_removing", False):
        return
    widget._removing = True  # type: ignore[attr-defined]

    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(1.0)
    widget.setGraphicsEffect(effect)

    fade = QPropertyAnimation(effect, b"opacity", widget)
    fade.setDuration(duration_ms)
    fade.setStartValue(1.0)
    fade.setEndValue(0.0)
    fade.setEasingCurve(QEasingCurve.Type.OutCubic)

    start_h = max(1, widget.height())
    collapse = QPropertyAnimation(widget, b"maximumHeight", widget)
    collapse.setDuration(duration_ms)
    collapse.setStartValue(start_h)
    collapse.setEndValue(0)
    collapse.setEasingCurve(QEasingCurve.Type.OutCubic)

    group = QParallelAnimationGroup(widget)
    group.addAnimation(fade)
    group.addAnimation(collapse)
    group.finished.connect(on_finished)
    widget._exit_anim = group  # type: ignore[attr-defined]
    group.start()


def pulse_widget_border(widget: QWidget, duration_ms: int = 650) -> None:
    """Temporarily apply [pulse='true'] styling to highlight a widget."""
    widget.setProperty("pulse", "true")
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)

    def _reset() -> None:
        try:
            widget.setProperty("pulse", "false")
            st = widget.style()
            st.unpolish(widget)
            st.polish(widget)
        except RuntimeError:
            pass

    QTimer.singleShot(duration_ms, _reset)


def animate_fade_out(
    widget: QWidget,
    on_finished: Callable[[], None] | None = None,
    duration_ms: int = 180,
) -> QPropertyAnimation | None:
    """Fade a visible widget smoothly to transparent, then invoke on_finished."""
    if not widget.isVisible():
        if on_finished is not None:
            on_finished()
        return None

    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(1.0)
    widget.setGraphicsEffect(effect)

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration_ms)
    anim.setStartValue(1.0)
    anim.setEndValue(0.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        try:
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass
        if on_finished is not None:
            on_finished()

    anim.finished.connect(_cleanup)
    widget._exit_fade_anim = anim  # type: ignore[attr-defined]
    anim.start()
    return anim


@lru_cache(maxsize=256)
def _parse_rgba_components(raw: str) -> tuple[int, int, int, int, bool]:
    m = _RGBA_RE.match(raw)
    if m:
        r = max(0, min(255, int(m.group(1))))
        g = max(0, min(255, int(m.group(2))))
        b = max(0, min(255, int(m.group(3))))
        a_str = m.group(4)
        if a_str is None:
            alpha = 255
        else:
            a_val = float(a_str)
            alpha = int(round(a_val * 255)) if a_val <= 1.0 else max(0, min(255, int(round(a_val))))
        return (r, g, b, alpha, True)
    col = QColor(raw)
    if col.isValid():
        return (col.red(), col.green(), col.blue(), col.alpha(), True)
    return (0, 0, 0, 255, False)


def parse_css_color(value: str | QColor) -> QColor:
    """Parse hex (#RRGGBB) or CSS rgba(r, g, b, a) strings into a QColor."""
    if isinstance(value, QColor):
        return QColor(value)
    raw = (value or "").strip()
    r, g, b, a, valid = _parse_rgba_components(raw)
    return QColor(r, g, b, a) if valid else QColor(raw)


def blend_colors(c1: str | QColor, c2: str | QColor, ratio: float) -> QColor:
    """Linearly interpolate between two colors by ratio in [0.0, 1.0]."""
    t = max(0.0, min(1.0, float(ratio)))
    if isinstance(c1, QColor):
        r1, g1, b1, a1 = c1.red(), c1.green(), c1.blue(), c1.alpha()
    else:
        r1, g1, b1, a1, _ = _parse_rgba_components((c1 or "").strip())

    if isinstance(c2, QColor):
        r2, g2, b2, a2 = c2.red(), c2.green(), c2.blue(), c2.alpha()
    else:
        r2, g2, b2, a2, _ = _parse_rgba_components((c2 or "").strip())

    # Avoid dark/muddy interpolation when fading in from a fully transparent background
    if a1 == 0 and a2 > 0:
        r1, g1, b1 = r2, g2, b2
    elif a2 == 0 and a1 > 0:
        r2, g2, b2 = r1, g1, b1

    r = int(round(r1 + (r2 - r1) * t))
    g = int(round(g1 + (g2 - g1) * t))
    b = int(round(b1 + (b2 - b1) * t))
    a = int(round(a1 + (a2 - a1) * t))
    return QColor(r, g, b, a)


def color_to_css_rgba(color: QColor) -> str:
    """Format a QColor as a QSS-compatible rgba(r, g, b, a) string."""
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


class ButtonHoverAnimator(QObject):
    """Smoothly fades pill button colors in/out on mouse hover without QSS flicker."""

    def __init__(
        self,
        button: QPushButton,
        theme_mode_getter: Callable[[], str] | str = "dark",
        duration_ms: int = 180,
    ) -> None:
        super().__init__(button)
        self._button = button
        self._theme_mode_getter = (
            theme_mode_getter
            if callable(theme_mode_getter)
            else (lambda mode=theme_mode_getter: mode)
        )
        self._progress = 0.0
        self._last_style = ""
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(duration_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_tick)
        button.installEventFilter(self)
        self._apply_interpolated_style()

    def hover_progress(self) -> float:
        return self._progress

    def set_hover_progress(self, value: float) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        self._apply_interpolated_style()

    def refresh_theme(self) -> None:
        """Re-apply button colors for the current theme mode."""
        self._apply_interpolated_style()

    def _on_tick(self, value: object) -> None:
        try:
            self.set_hover_progress(float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            pass

    def _palette_for_button(self) -> tuple[str, str, str, str, str, str, int, tuple[int, int], int]:
        t = get_theme_tokens(self._theme_mode_getter())
        kind = self._button.objectName()
        custom_radius = self._button.property("cornerRadius")
        override_radius = custom_radius if isinstance(custom_radius, int) and custom_radius > 0 else None

        if kind == "PrimaryButton":
            bg1, bg2, bd1, bd2, fg1, fg2, radius, pad_vh, weight = (
                t.accent_primary,
                t.accent_hover,
                t.accent_primary,
                t.accent_hover,
                t.accent_text,
                t.accent_text,
                21,
                (8, 20),
                600,
            )
        elif kind == "GhostButton":
            bg1, bg2, bd1, bd2, fg1, fg2, radius, pad_vh, weight = (
                t.bg_button,
                t.bg_button_hover,
                t.border_subtle,
                t.border_subtle,
                t.text_secondary,
                t.text_primary,
                14,
                (5, 12),
                500,
            )
        elif kind == "GhostAccent":
            bg1, bg2, bd1, bd2, fg1, fg2, radius, pad_vh, weight = (
                t.accent_pill_bg,
                t.accent_pill_hover,
                t.accent_pill_border,
                t.accent_pill_border,
                t.accent_primary,
                t.accent_hover,
                14,
                (5, 12),
                600,
            )
        elif kind == "GhostDanger":
            bg1, bg2, bd1, bd2, fg1, fg2, radius, pad_vh, weight = (
                t.danger_pill_bg,
                t.danger_pill_hover,
                t.danger_pill_border,
                t.danger_pill_border,
                t.danger_text,
                t.danger_text,
                14,
                (5, 12),
                500,
            )
        else:
            bg1, bg2, bd1, bd2, fg1, fg2, radius, pad_vh, weight = (
                t.bg_button,
                t.bg_button_hover,
                t.border_subtle,
                t.border_subtle,
                t.text_primary,
                t.text_primary,
                16,
                (7, 16),
                500,
            )
        return (bg1, bg2, bd1, bd2, fg1, fg2, override_radius or radius, pad_vh, weight)

    def _apply_interpolated_style(self) -> None:
        t = get_theme_tokens(self._theme_mode_getter())
        bg1, bg2, bd1, bd2, fg1, fg2, radius, (pad_v, pad_h), weight = self._palette_for_button()
        obj = self._button.objectName()
        selector = f"QPushButton#{obj}" if obj else "QPushButton"

        if not self._button.isEnabled():
            style = (
                f"{selector}, {selector}:hover, {selector}:pressed, {selector}:disabled {{"
                f" background-color: {t.bg_surface};"
                f" border: none;"
                f" color: {t.text_disabled};"
                f" border-radius: {radius}px;"
                f" margin: 2px;"
                f" padding: {pad_v}px {pad_h}px;"
                f" font-weight: {weight};"
                f" }}"
            )
        else:
            top_bg = color_to_css_rgba(parse_css_color(bg1))
            bottom_bg = color_to_css_rgba(blend_colors(bg1, bg2, self._progress))
            if self._progress <= 0.001:
                bg_rule = top_bg
            else:
                bg_rule = (
                    f"qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                    f"stop:0 {top_bg}, stop:1 {bottom_bg})"
                )
            fg = color_to_css_rgba(blend_colors(fg1, fg2, self._progress))

            # Expand pill by up to 2px on each side inside a 2px reserved margin so neighbors never shift
            grow = int(round(2.0 * self._progress))
            margin = 2 - grow
            cur_pad_v = pad_v + grow
            cur_pad_h = pad_h + grow
            cur_radius = radius + (1 if grow >= 2 else 0)

            # Include :hover and :pressed pseudo-states so app-level QSS :hover rules
            # never flash over the inline animated style on Enter or Press.
            style = (
                f"{selector}, {selector}:hover, {selector}:pressed, {selector}:focus {{"
                f" background-color: {bg_rule};"
                f" border: none;"
                f" color: {fg};"
                f" border-radius: {cur_radius}px;"
                f" margin: {margin}px;"
                f" padding: {cur_pad_v}px {cur_pad_h}px;"
                f" font-weight: {weight};"
                f" }}"
            )

        if style != self._last_style:
            self._last_style = style
            self._button.setStyleSheet(style)

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        if not self._button.isVisible():
            self.set_hover_progress(target)
            return
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(target)
        self._anim.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if watched is self._button:
            etype = event.type()
            if etype == QEvent.Type.Enter and self._button.isEnabled():
                self._animate_to(1.0)
            elif etype == QEvent.Type.Leave:
                self._animate_to(0.0)
            elif etype == QEvent.Type.EnabledChange:
                if not self._button.isEnabled():
                    self._anim.stop()
                    self._progress = 0.0
                self._apply_interpolated_style()
        return super().eventFilter(watched, event)


def install_button_hover_animation(
    button: QPushButton,
    theme_mode_getter: Callable[[], str] | str = "dark",
) -> ButtonHoverAnimator:
    """Attach smooth hover color fade-in animation to a QPushButton."""
    existing = getattr(button, "_hover_animator", None)
    if isinstance(existing, ButtonHoverAnimator):
        return existing
    animator = ButtonHoverAnimator(button, theme_mode_getter=theme_mode_getter)
    button._hover_animator = animator  # type: ignore[attr-defined]
    return animator


def refresh_button_hover_animations(root: QWidget) -> None:
    """Refresh all ButtonHoverAnimator instances under root after a theme change."""
    for btn in root.findChildren(QPushButton):
        animator = getattr(btn, "_hover_animator", None)
        if isinstance(animator, ButtonHoverAnimator):
            animator.refresh_theme()


class CardHoverAnimator(QObject):
    """Smoothly animates a TaskCard's top-to-bottom hover gradient without layout shift."""

    def __init__(
        self,
        card: QWidget,
        theme_mode_getter: Callable[[], str] | str = "dark",
        duration_ms: int = 180,
    ) -> None:
        super().__init__(card)
        self._card = card
        self._theme_mode_getter = (
            theme_mode_getter
            if callable(theme_mode_getter)
            else (lambda mode=theme_mode_getter: mode)
        )
        self._progress = 0.0
        self._last_style = ""
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(duration_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_tick)
        card.installEventFilter(self)
        self._apply_style()

    def hover_progress(self) -> float:
        return self._progress

    def set_hover_progress(self, value: float) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        self._apply_style()

    def refresh_theme(self) -> None:
        self._apply_style()

    def _on_tick(self, value: object) -> None:
        try:
            self.set_hover_progress(float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            pass

    def _apply_style(self) -> None:
        t = get_theme_tokens(self._theme_mode_getter())
        top_bg = color_to_css_rgba(parse_css_color(t.bg_surface))
        bottom_bg = color_to_css_rgba(blend_colors(t.bg_surface, t.bg_elevated, self._progress))
        if self._progress <= 0.001:
            bg_rule = top_bg
        else:
            bg_rule = (
                f"qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 {top_bg}, stop:1 {bottom_bg})"
            )
        style = (
            f"QFrame#TaskCard, QFrame#TaskCard:hover {{"
            f" background-color: {bg_rule};"
            f" border: 1px solid {t.border_subtle};"
            f" border-radius: 10px;"
            f" }}"
        )
        if style != self._last_style:
            self._last_style = style
            self._card.setStyleSheet(style)

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        if not self._card.isVisible():
            self.set_hover_progress(target)
            return
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(target)
        self._anim.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if watched is self._card:
            etype = event.type()
            if etype == QEvent.Type.Enter:
                self._animate_to(1.0)
            elif etype == QEvent.Type.Leave:
                self._animate_to(0.0)
        return super().eventFilter(watched, event)


def install_card_hover_animation(
    card: QWidget,
    theme_mode_getter: Callable[[], str] | str = "dark",
) -> CardHoverAnimator:
    """Attach smooth hover gradient animation to a TaskCard widget."""
    existing = getattr(card, "_card_hover_animator", None)
    if isinstance(existing, CardHoverAnimator):
        return existing
    animator = CardHoverAnimator(card, theme_mode_getter=theme_mode_getter)
    card._card_hover_animator = animator  # type: ignore[attr-defined]
    return animator
