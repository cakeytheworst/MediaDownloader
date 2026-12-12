"""Crisp resolution-independent vector glyphs rendered via QPainter."""

from __future__ import annotations

from functools import lru_cache

from downloader.ui.qt import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPointF,
    QRectF,
    Qt,
)


def _pen(color: QColor, width: float = 1.6) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


@lru_cache(maxsize=256)
def render_glyph_pixmap(name: str, color: str, size: int = 16) -> QPixmap:
    """Render a vector glyph onto a transparent HiDPI-friendly QPixmap."""
    scale = 2  # Render at 2x for crisp edges on standard and HiDPI displays
    px_size = max(8, size * scale)
    pix = QPixmap(px_size, px_size)
    pix.fill(Qt.GlobalColor.transparent)
    pix.setDevicePixelRatio(float(scale))

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    col = QColor(color)
    # Normalize coordinate space to 16x16 virtual canvas
    s = size / 16.0
    painter.scale(s, s)
    painter.setPen(_pen(col, 1.5))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    key = name.strip().lower()

    if key == "folder":
        path = QPainterPath()
        path.moveTo(2.0, 4.5)
        path.lineTo(6.2, 4.5)
        path.lineTo(7.7, 6.0)
        path.lineTo(14.0, 6.0)
        path.lineTo(14.0, 12.5)
        path.lineTo(2.0, 12.5)
        path.closeSubpath()
        painter.drawPath(path)

    elif key == "settings":
        # Distinct mechanical cog/gear: hollow center ring + outer gear body + 6 broad teeth
        painter.setPen(_pen(col, 1.5))
        painter.drawEllipse(QRectF(6.0, 6.0, 4.0, 4.0))
        painter.drawEllipse(QRectF(3.6, 3.6, 8.8, 8.8))
        painter.setPen(_pen(col, 2.2))
        for angle_deg in range(0, 360, 60):
            painter.save()
            painter.translate(8.0, 8.0)
            painter.rotate(angle_deg)
            painter.drawLine(QPointF(0.0, -4.6), QPointF(0.0, -6.2))
            painter.restore()

    elif key == "download":
        painter.drawLine(QPointF(8.0, 2.5), QPointF(8.0, 10.5))
        painter.drawLine(QPointF(4.8, 7.6), QPointF(8.0, 10.8))
        painter.drawLine(QPointF(11.2, 7.6), QPointF(8.0, 10.8))
        path = QPainterPath()
        path.moveTo(2.8, 11.2)
        path.lineTo(2.8, 13.4)
        path.lineTo(13.2, 13.4)
        path.lineTo(13.2, 11.2)
        painter.drawPath(path)

    elif key == "paste":
        painter.drawRoundedRect(QRectF(3.5, 3.5, 9.0, 10.5), 1.6, 1.6)
        painter.drawRoundedRect(QRectF(5.7, 2.0, 4.6, 2.5), 1.0, 1.0)
        painter.drawLine(QPointF(5.6, 7.5), QPointF(10.4, 7.5))
        painter.drawLine(QPointF(5.6, 10.2), QPointF(9.2, 10.2))

    elif key == "import":
        path = QPainterPath()
        path.moveTo(4.0, 2.4)
        path.lineTo(9.8, 2.4)
        path.lineTo(12.6, 5.2)
        path.lineTo(12.6, 13.6)
        path.lineTo(4.0, 13.6)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(8.3, 6.6), QPointF(8.3, 11.0))
        painter.drawLine(QPointF(6.1, 8.8), QPointF(10.5, 8.8))

    elif key == "options":
        # Horizontal sliders
        for y, knob_x in ((4.5, 6.0), (8.0, 10.5), (11.5, 7.2)):
            painter.drawLine(QPointF(2.5, y), QPointF(13.5, y))
            painter.setBrush(col)
            painter.drawEllipse(QPointF(knob_x, y), 1.4, 1.4)
            painter.setBrush(Qt.BrushStyle.NoBrush)

    elif key in ("play", "resume"):
        path = QPainterPath()
        path.moveTo(4.8, 3.2)
        path.lineTo(12.6, 8.0)
        path.lineTo(4.8, 12.8)
        path.closeSubpath()
        painter.setBrush(col)
        painter.drawPath(path)

    elif key == "pause":
        painter.setBrush(col)
        painter.drawRoundedRect(QRectF(4.2, 3.4, 2.4, 9.2), 0.8, 0.8)
        painter.drawRoundedRect(QRectF(9.4, 3.4, 2.4, 9.2), 0.8, 0.8)

    elif key == "retry":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 40 * 16, 280 * 16)
        # Arrowhead at top-right
        painter.drawLine(QPointF(10.8, 3.0), QPointF(12.8, 4.8))
        painter.drawLine(QPointF(12.8, 4.8), QPointF(10.2, 5.8))

    elif key == "cancel":
        painter.drawLine(QPointF(4.0, 4.0), QPointF(12.0, 12.0))
        painter.drawLine(QPointF(12.0, 4.0), QPointF(4.0, 12.0))

    elif key in ("remove", "trash"):
        painter.drawLine(QPointF(3.0, 4.5), QPointF(13.0, 4.5))
        painter.drawLine(QPointF(6.2, 2.8), QPointF(9.8, 2.8))
        path = QPainterPath()
        path.moveTo(4.4, 4.5)
        path.lineTo(5.2, 13.0)
        path.lineTo(10.8, 13.0)
        path.lineTo(11.6, 4.5)
        painter.drawPath(path)

    elif key == "search":
        painter.drawEllipse(QRectF(2.8, 2.8, 7.6, 7.6))
        painter.drawLine(QPointF(9.3, 9.3), QPointF(13.2, 13.2))

    elif key == "sun":
        painter.drawEllipse(QRectF(5.4, 5.4, 5.2, 5.2))
        for angle_deg in range(0, 360, 45):
            painter.save()
            painter.translate(8.0, 8.0)
            painter.rotate(angle_deg)
            painter.drawLine(QPointF(0.0, -5.0), QPointF(0.0, -6.6))
            painter.restore()

    elif key == "moon":
        path = QPainterPath()
        path.moveTo(10.6, 2.8)
        path.cubicTo(6.4, 2.8, 3.4, 5.8, 3.4, 9.4)
        path.cubicTo(3.4, 12.6, 6.2, 13.6, 9.4, 13.6)
        path.cubicTo(11.6, 13.6, 13.0, 12.2, 13.4, 10.6)
        path.cubicTo(11.2, 11.4, 8.8, 10.4, 8.2, 8.2)
        path.cubicTo(7.6, 6.0, 8.8, 3.8, 10.6, 2.8)
        painter.drawPath(path)

    elif key == "video":
        painter.drawRoundedRect(QRectF(2.2, 3.4, 11.6, 9.2), 1.8, 1.8)
        path = QPainterPath()
        path.moveTo(6.6, 5.8)
        path.lineTo(10.4, 8.0)
        path.lineTo(6.6, 10.2)
        path.closeSubpath()
        painter.setBrush(col)
        painter.drawPath(path)

    elif key == "audio":
        painter.drawLine(QPointF(6.4, 11.2), QPointF(6.4, 4.0))
        painter.drawLine(QPointF(6.4, 4.0), QPointF(12.0, 3.0))
        painter.drawLine(QPointF(12.0, 3.0), QPointF(12.0, 10.0))
        painter.setBrush(col)
        painter.drawEllipse(QPointF(4.8, 11.6), 1.7, 1.4)
        painter.drawEllipse(QPointF(10.4, 10.4), 1.7, 1.4)

    elif key == "check":
        painter.drawLine(QPointF(3.4, 8.4), QPointF(6.6, 11.6))
        painter.drawLine(QPointF(6.6, 11.6), QPointF(12.6, 4.6))

    elif key == "chevron_down":
        painter.drawLine(QPointF(4.0, 6.0), QPointF(8.0, 10.0))
        painter.drawLine(QPointF(8.0, 10.0), QPointF(12.0, 6.0))

    elif key == "globe":
        painter.drawEllipse(QRectF(2.2, 2.2, 11.6, 11.6))
        painter.drawEllipse(QRectF(5.2, 2.2, 5.6, 11.6))
        painter.drawLine(QPointF(2.4, 8.0), QPointF(13.6, 8.0))

    elif key == "win_minimize":
        painter.setPen(_pen(col, 1.35))
        painter.drawLine(QPointF(3.5, 8.0), QPointF(12.5, 8.0))

    elif key == "win_maximize":
        painter.setPen(_pen(col, 1.35))
        painter.drawRoundedRect(QRectF(3.6, 3.6, 8.8, 8.8), 1.2, 1.2)

    elif key == "win_restore":
        painter.setPen(_pen(col, 1.3))
        painter.drawRoundedRect(QRectF(3.2, 5.2, 7.4, 7.4), 1.0, 1.0)
        back = QPainterPath()
        back.moveTo(5.4, 5.2)
        back.lineTo(5.4, 3.4)
        back.lineTo(12.6, 3.4)
        back.lineTo(12.6, 10.6)
        back.lineTo(10.6, 10.6)
        painter.drawPath(back)

    elif key == "win_close":
        painter.setPen(_pen(col, 1.4))
        painter.drawLine(QPointF(4.0, 4.0), QPointF(12.0, 12.0))
        painter.drawLine(QPointF(12.0, 4.0), QPointF(4.0, 12.0))

    painter.end()
    return pix


@lru_cache(maxsize=256)
def render_brand_logo_pixmap(
    platform: str,
    size: int = 16,
    fallback_color: str = "#8f8b99",
    monochrome_color: str | None = None,
) -> QPixmap:
    """Render an official colored (or monochrome cutout) brand logo pixmap."""
    key = (platform or "").strip().lower()
    scale = 2
    px_size = max(8, size * scale)
    mono = QColor(monochrome_color) if monochrome_color else None

    if "youtube" in key:
        pix = QPixmap(px_size, px_size)
        pix.fill(Qt.GlobalColor.transparent)
        pix.setDevicePixelRatio(float(scale))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(size / 16.0, size / 16.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mono if mono is not None else QColor("#FF0000"))
        painter.drawRoundedRect(QRectF(1.0, 2.8, 14.0, 10.4), 3.0, 3.0)

        tri = QPainterPath()
        tri.moveTo(6.3, 5.6)
        tri.lineTo(6.3, 10.4)
        tri.lineTo(10.7, 8.0)
        tri.closeSubpath()
        if mono is not None:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.setBrush(Qt.GlobalColor.transparent)
        else:
            painter.setBrush(QColor("#FFFFFF"))
        painter.drawPath(tri)
        painter.end()
        return pix

    if "spotify" in key:
        pix = QPixmap(px_size, px_size)
        pix.fill(Qt.GlobalColor.transparent)
        pix.setDevicePixelRatio(float(scale))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(size / 16.0, size / 16.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mono if mono is not None else QColor("#1DB954"))
        painter.drawEllipse(QRectF(1.0, 1.0, 14.0, 14.0))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        if mono is not None:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            wave_color = QColor(0, 0, 0, 255)
        else:
            wave_color = QColor("#FFFFFF")
        for (x1, y1, cx, cy, x2, y2, w) in (
            (4.2, 5.8, 8.0, 4.3, 11.8, 6.4, 1.45),
            (4.8, 8.2, 8.0, 7.0, 11.1, 8.7, 1.3),
            (5.4, 10.5, 8.0, 9.6, 10.4, 10.9, 1.15),
        ):
            painter.setPen(_pen(wave_color, w))
            wave = QPainterPath()
            wave.moveTo(x1, y1)
            wave.quadTo(cx, cy, x2, y2)
            painter.drawPath(wave)
        painter.end()
        return pix

    if "soundcloud" in key:
        pix = QPixmap(px_size, px_size)
        pix.fill(Qt.GlobalColor.transparent)
        pix.setDevicePixelRatio(float(scale))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(size / 16.0, size / 16.0)

        sc_color = mono if mono is not None else QColor("#FF5500")
        painter.setPen(_pen(sc_color, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for bx, by_top in ((1.4, 8.4), (2.8, 6.8), (4.2, 5.6), (5.6, 6.4), (7.0, 4.8)):
            painter.drawLine(QPointF(bx, by_top), QPointF(bx, 11.8))

        cloud = QPainterPath()
        cloud.moveTo(8.2, 11.8)
        cloud.lineTo(8.2, 5.2)
        cloud.cubicTo(9.8, 4.0, 12.2, 4.7, 12.6, 6.8)
        cloud.cubicTo(14.1, 6.8, 15.0, 8.0, 15.0, 9.6)
        cloud.cubicTo(15.0, 11.0, 14.3, 11.8, 13.4, 11.8)
        cloud.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(sc_color)
        painter.drawPath(cloud)
        painter.end()
        return pix

    return render_glyph_pixmap("globe", monochrome_color or fallback_color, size)


def glyph_icon(name: str, color: str, size: int = 16) -> QIcon:
    """Return a QIcon rendered from the named vector glyph."""
    return QIcon(render_glyph_pixmap(name, color, size))
