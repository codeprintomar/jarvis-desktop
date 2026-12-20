"""The little floating circle that sits on the desktop and shows what Jarvis is
doing: idle, listening, thinking, speaking, or something went wrong.

It is a frameless, always-on-top window with a translucent background, so all
you see is the circle. Drag it anywhere; a click opens the chat; a right click
gives the same menu as the tray icon.
"""
from __future__ import annotations

import math

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF,
                         QRadialGradient)
from PyQt5.QtWidgets import (QAction, QFrame, QMenu, QTextBrowser, QVBoxLayout,
                             QWidget)

import theme

STATE_COLORS = {
    "idle": "#4c8dff",
    "listening": "#39d98a",
    "thinking": "#f2b84b",
    "speaking": "#a98bff",
    "error": "#ff6b6b",
}

STATE_LABELS = {
    "idle": "جاهز",
    "listening": "بسمعك",
    "thinking": "بيفكر",
    "speaking": "بيرد",
    "error": "فيه مشكلة",
}


class MessageCard(QWidget):
    """A small readable card beside the circle: the last message, nothing else.

    It is its own always-on-top window (a tooltip this size was the ugly grey box
    he saw), it never covers the circle, and it follows it when it is dragged.
    """

    POINTER = 9
    RADIUS = 14
    MAX_W = 300
    MAX_H = 180

    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._accent = QColor(theme.ACCENT)
        self._side = "right"                 # which edge carries the pointer
        self.on_click = None
        self.viewer = QTextBrowser(self)
        self.viewer.setFrameShape(QFrame.NoFrame)
        self.viewer.setStyleSheet(
            f"QTextBrowser {{ background: transparent; border: none; color: {theme.TEXT}; "
            f"font-family: '{theme.FONT}', 'Segoe UI', sans-serif; font-size: 12px; }}")
        self.viewer.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.viewer.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    # -- content
    def set_message(self, text: str, accent: str) -> None:
        self._accent = QColor(accent)
        self.viewer.setPlainText(text or "")
        document = self.viewer.document()
        document.setDocumentMargin(0)
        # Lay out at the biggest size first, so the wrap width is final, then
        # shrink the card to the text instead of leaving a tall empty box.
        self.setFixedSize(self.MAX_W + self.POINTER, self.MAX_H)
        self.viewer.setGeometry(self._text_rect())
        document.setTextWidth(self.viewer.width())
        wanted = int(document.size().height()) + 24
        height = max(64, min(self.MAX_H, wanted))
        self.setFixedSize(self.MAX_W + self.POINTER, height)
        self.viewer.setGeometry(self._text_rect())
        self.update()

    def _text_rect(self):
        left = 12 if self._side == "right" else self.POINTER + 12
        right = self.POINTER + 12 if self._side == "right" else 12
        return QRect(left, 12, self.width() - left - right, self.height() - 24)

    # -- painting
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        body = QRectF(self.rect())
        if self._side == "right":
            body.setRight(self.width() - self.POINTER)
        else:
            body.setLeft(self.POINTER)
        path = QPainterPath()
        path.addRoundedRect(body, self.RADIUS, self.RADIUS)
        painter.fillPath(path, QColor(theme.PANEL))
        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.drawPath(path)

        middle = body.center().y()
        pointer = QPolygonF()
        if self._side == "right":
            pointer << QPointF(body.right() - 1, middle - 7)
            pointer << QPointF(self.width() - 1, middle)
            pointer << QPointF(body.right() - 1, middle + 7)
        else:
            pointer << QPointF(body.left() + 1, middle - 7)
            pointer << QPointF(0, middle)
            pointer << QPointF(body.left() + 1, middle + 7)
        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.setBrush(QColor(theme.PANEL))
        painter.drawPolygon(pointer)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._accent)
        if self._side == "right":
            painter.drawRoundedRect(QRectF(body.right() - 5, body.top() + 14, 3,
                                           max(10.0, body.height() - 28)), 1.5, 1.5)
        else:
            painter.drawRoundedRect(QRectF(body.left() + 2, body.top() + 14, 3,
                                           max(10.0, body.height() - 28)), 1.5, 1.5)
        painter.end()

    # -- placement
    def place_beside(self, orb_rect, screen_rect) -> None:
        gap = 6
        x = orb_rect.left() - self.width() - gap
        self._side = "right"
        if x < screen_rect.left() + 4:
            x = orb_rect.right() + gap
            self._side = "left"
        y = orb_rect.center().y() - self.height() // 2
        y = max(screen_rect.top() + 6, min(y, screen_rect.bottom() - self.height() - 6))
        self.viewer.setGeometry(self._text_rect())
        self.move(x, y)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and callable(self.on_click):
            self.hide()
            self.on_click()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.hide()
        super().leaveEvent(event)


class StatusOrb(QWidget):
    clicked = pyqtSignal()
    talk_requested = pyqtSignal()
    screen_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    SIZE = 76                      # the circle itself
    MARGIN = 10                    # room for the glow

    def __init__(self, config, parent=None) -> None:
        super().__init__(parent, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.config = config
        self.state = "idle"
        self._phase = 0.0
        self._drag_from = None
        self._moved = False
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.SIZE + self.MARGIN * 2, self.SIZE + self.MARGIN * 2)
        self.setToolTip("جارفيس — " + STATE_LABELS["idle"])
        self.setWindowTitle("Jarvis")

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)                      # ~25 frames a second, cheap

        # Hovering shows the last thing that was said, after a short pause so it
        # never flashes while the circle is being dragged.
        self._last_message = ""
        self._card = None
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._show_last_message)

        self._place()

    # --------------------------------------------------------------- tooltip
    def set_last_message(self, text: str) -> None:
        """Remember the newest message so a hover can show it."""
        text = " ".join((text or "").split())
        self._last_message = text[:220]

    def _show_last_message(self) -> None:
        if not self._last_message or self.state == "listening":
            return
        if not self.underMouse():
            return
        if self._card is None:
            self._card = MessageCard()
            self._card.on_click = self.clicked.emit
        self._card.setCursor(Qt.PointingHandCursor)
        self._card.set_message(self._last_message,
                               STATE_COLORS.get(self.state, theme.ACCENT))
        self._card.place_beside(self.frameGeometry(), self._screen_rect())
        self._card.show()
        self._card.raise_()

    def _hide_card(self) -> None:
        if self._card is not None:
            self._card.hide()

    def _screen_rect(self):
        try:
            screen = self.screen()
            if screen is not None:
                return screen.availableGeometry()
        except Exception:
            pass
        from PyQt5.QtWidgets import QApplication
        return QApplication.primaryScreen().availableGeometry()

    def enterEvent(self, event) -> None:
        if self.state != "listening" and self._last_message:
            self._hover_timer.start(400)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_timer.stop()
        self._hide_card()
        super().leaveEvent(event)

    def moveEvent(self, event) -> None:
        if self._card is not None and self._card.isVisible():
            self._card.place_beside(self.frameGeometry(), self._screen_rect())
        super().moveEvent(event)

    # ------------------------------------------------------------------ state
    def set_state(self, state: str) -> None:
        if state not in STATE_COLORS:
            state = "idle"
        self.state = state
        self.setToolTip("جارفيس — " + STATE_LABELS[state])
        if state == "listening":
            self._hover_timer.stop()
            self._hide_card()
        self.update()

    def _tick(self) -> None:
        speed = {"thinking": 9.0, "listening": 5.0, "speaking": 6.0}.get(self.state, 1.6)
        self._phase = (self._phase + speed) % 360
        self.update()

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = QColor(STATE_COLORS[self.state])
        rect = QRectF(self.MARGIN, self.MARGIN, self.SIZE, self.SIZE)
        center = rect.center()

        breathe = 0.5 + 0.5 * math.sin(math.radians(self._phase * 2))
        pulse = {"idle": 0.35 + 0.25 * breathe,
                 "listening": 0.55 + 0.45 * breathe,
                 "thinking": 0.5,
                 "speaking": 0.45 + 0.4 * breathe,
                 "error": 0.8}[self.state]

        glow = QRadialGradient(center, self.SIZE * 0.62)
        glow_color = QColor(color)
        glow_color.setAlphaF(0.35 * pulse)
        glow.setColorAt(0.0, glow_color)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, self.SIZE * 0.62, self.SIZE * 0.62)

        # the dark body of the circle
        painter.setBrush(QColor(18, 21, 27, 242))
        painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 90), 1.4))
        painter.drawEllipse(rect)

        # ring: full and calm when idle, a spinning arc while it works
        ring_rect = rect.adjusted(5, 5, -5, -5)
        pen = QPen(color, 3.2)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if self.state == "thinking":
            painter.drawArc(ring_rect, int(-self._phase * 16), int(110 * 16))
            painter.drawArc(ring_rect, int((-self._phase + 180) * 16), int(60 * 16))
        elif self.state == "listening":
            span = int((120 + 90 * breathe) * 16)
            painter.drawArc(ring_rect, 90 * 16, span)
            painter.drawArc(ring_rect, 270 * 16, span)
        elif self.state == "speaking":
            painter.drawArc(ring_rect, int(-self._phase * 16), int(230 * 16))
        else:
            painter.drawArc(ring_rect, 0, 360 * 16)

        # the middle: a J when idle, sound bars when it is busy
        if self.state in ("idle", "error"):
            painter.setPen(QColor(color))
            font = QFont("Segoe UI", 18, QFont.Bold)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignCenter, "J")
        elif self.state == "thinking":
            for index in range(3):
                glow_alpha = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(
                    math.radians(self._phase * 4 - index * 55)))
                dot = QColor(color)
                dot.setAlphaF(glow_alpha)
                painter.setPen(Qt.NoPen)
                painter.setBrush(dot)
                painter.drawEllipse(center + QPointF((index - 1) * 13, 0), 4.2, 4.2)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            bars = 3
            width = 4.0
            gap = 5.0
            total = bars * width + (bars - 1) * gap
            start = center.x() - total / 2
            for index in range(bars):
                height = 12 + 16 * (0.5 + 0.5 * math.sin(
                    math.radians(self._phase * 3 + index * 45)))
                bar = QRectF(start + index * (width + gap), center.y() - height / 2,
                             width, height)
                painter.drawRoundedRect(bar, 2, 2)
        painter.end()

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_from = event.globalPos() - self.frameGeometry().topLeft()
            self._moved = False
            event.accept()
        elif event.button() == Qt.RightButton:
            self._menu().exec_(event.globalPos())

    def mouseMoveEvent(self, event) -> None:
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_from)
            self._moved = True
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._drag_from is not None:
            self._drag_from = None
            if self._moved:
                self._save_position()
            else:
                self.clicked.emit()
            event.accept()

    def _menu(self) -> QMenu:
        menu = QMenu()
        open_action = QAction("افتح جارفيس", menu)
        open_action.triggered.connect(self.clicked.emit)
        talk_action = QAction("اتكلم معايا", menu)
        talk_action.triggered.connect(self.talk_requested.emit)
        screen_action = QAction("بص على الشاشة", menu)
        screen_action.triggered.connect(self.screen_requested.emit)
        settings_action = QAction("الإعدادات", menu)
        settings_action.triggered.connect(self.settings_requested.emit)
        hide_action = QAction("إخفاء الدايرة", menu)
        hide_action.triggered.connect(self.hide)
        quit_action = QAction("خروج", menu)
        quit_action.triggered.connect(self.quit_requested.emit)
        for action in (open_action, talk_action, screen_action, settings_action):
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction(hide_action)
        menu.addAction(quit_action)
        return menu

    # --------------------------------------------------------------- geometry
    def _place(self) -> None:
        x, y = self.config.get("orb_x"), self.config.get("orb_y")
        if isinstance(x, int) and isinstance(y, int):
            self.move(x, y)
            return
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            self.move(screen.right() - self.width() - 24,
                      screen.bottom() - self.height() - 90)

    def _save_position(self) -> None:
        self.config.set("orb_x", self.x())
        self.config.set("orb_y", self.y())
        self.config.save()
