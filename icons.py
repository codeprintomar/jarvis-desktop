"""Small painted icons, so the window looks the same on every Windows machine
without depending on an emoji font being installed."""
from __future__ import annotations

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

import theme


def _canvas(size: int):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(theme.TEXT))
    pen.setWidthF(max(1.4, size * 0.085))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    return pixmap, painter


def mic_icon(size: int = 44, color: str = theme.TEXT) -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(QPen(QColor(color), max(1.4, size * 0.085), Qt.SolidLine, Qt.RoundCap))
    s = size
    painter.drawRoundedRect(QRectF(s * 0.38, s * 0.16, s * 0.24, s * 0.40), s * 0.12, s * 0.12)
    painter.drawArc(QRectF(s * 0.28, s * 0.34, s * 0.44, s * 0.34), 180 * 16, 180 * 16)
    painter.drawLine(QPointF(s * 0.5, s * 0.68), QPointF(s * 0.5, s * 0.82))
    painter.drawLine(QPointF(s * 0.34, s * 0.82), QPointF(s * 0.66, s * 0.82))
    painter.end()
    return QIcon(pixmap)


def monitor_icon(size: int = 44, color: str = theme.TEXT) -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(QPen(QColor(color), max(1.4, size * 0.085), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    s = size
    painter.drawRoundedRect(QRectF(s * 0.16, s * 0.2, s * 0.68, s * 0.46), s * 0.08, s * 0.08)
    painter.drawLine(QPointF(s * 0.5, s * 0.66), QPointF(s * 0.5, s * 0.8))
    painter.drawLine(QPointF(s * 0.34, s * 0.8), QPointF(s * 0.66, s * 0.8))
    painter.end()
    return QIcon(pixmap)


def gear_icon(size: int = 40, color: str = theme.TEXT) -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(QPen(QColor(color), max(1.2, size * 0.075), Qt.SolidLine, Qt.RoundCap))
    s = size
    painter.drawEllipse(QRectF(s * 0.3, s * 0.3, s * 0.4, s * 0.4))
    painter.drawEllipse(QRectF(s * 0.43, s * 0.43, s * 0.14, s * 0.14))
    import math
    for step in range(6):
        angle = math.radians(step * 60)
        x1, y1 = s * 0.5 + math.cos(angle) * s * 0.24, s * 0.5 + math.sin(angle) * s * 0.24
        x2, y2 = s * 0.5 + math.cos(angle) * s * 0.34, s * 0.5 + math.sin(angle) * s * 0.34
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    painter.end()
    return QIcon(pixmap)


def send_icon(size: int = 40, color: str = "#ffffff") -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    s = size
    triangle = QPolygonF([QPointF(s * 0.2, s * 0.18), QPointF(s * 0.84, s * 0.5),
                          QPointF(s * 0.2, s * 0.82), QPointF(s * 0.36, s * 0.5)])
    painter.drawPolygon(triangle)
    painter.end()
    return QIcon(pixmap)


def grid_icon(size: int = 40, color: str = theme.TEXT) -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(QPen(QColor(color), max(1.2, size * 0.07), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    s = size
    for row in range(2):
        for column in range(2):
            painter.drawRoundedRect(
                QRectF(s * (0.18 + column * 0.34), s * (0.18 + row * 0.34),
                       s * 0.26, s * 0.26), s * 0.06, s * 0.06)
    painter.end()
    return QIcon(pixmap)


def chat_icon(size: int = 40, color: str = theme.TEXT) -> QIcon:
    pixmap, painter = _canvas(size)
    painter.setPen(QPen(QColor(color), max(1.4, size * 0.08), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    s = size
    painter.drawRoundedRect(QRectF(s * 0.16, s * 0.20, s * 0.68, s * 0.50), s * 0.16, s * 0.16)
    painter.drawLine(QPointF(s * 0.34, s * 0.70), QPointF(s * 0.30, s * 0.84))
    painter.drawLine(QPointF(s * 0.30, s * 0.84), QPointF(s * 0.46, s * 0.70))
    painter.end()
    return QIcon(pixmap)


def logo_pixmap(size: int = 64) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(theme.ACCENT))
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24)
    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", int(size * 0.5), QFont.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "J")
    painter.end()
    return pixmap


def logo_round_pixmap(size: int = 128) -> QPixmap:
    """The emblem on the dashboard hero: a ring, a soft fill and the letter."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    ring = QColor(theme.ACCENT)
    ring.setAlpha(90)
    painter.setPen(QPen(ring, max(2.0, size * 0.025)))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    inner = QColor(theme.ACCENT)
    inner.setAlpha(38)
    painter.setPen(Qt.NoPen)
    painter.setBrush(inner)
    inset = size * 0.16
    painter.drawEllipse(QRectF(inset, inset, size - inset * 2, size - inset * 2))
    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", int(size * 0.34), QFont.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "J")
    painter.end()
    return pixmap


def logo_icon(size: int = 64) -> QIcon:
    return QIcon(logo_pixmap(size))
