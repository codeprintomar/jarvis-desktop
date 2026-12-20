"""The dashboard: the shape of the reference he sent, in the app's own colours.

Left rail with labelled items, a hero column with the name and the listening
button, and a grid of cards: System Status, Quick Actions, Today, Recent
Activity, Features, Quick Note. Everything is a plain Qt widget drawn with one
stylesheet, so it stays quick on a 4 GB laptop: no avatar art, no animation,
only a light glow on the gauges and the active rail item.
"""
from __future__ import annotations

import datetime
from pathlib import Path

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QSizePolicy,
                             QToolButton, QVBoxLayout, QWidget)

import assistant
import config as config_module
import icons
import theme


def hero_pixmap(size: int = 132):
    """The face from his reference, cut out of the picture he sent.

    Falls back to the app emblem when the picture is not in the build, so the
    dashboard can never come up with an empty hole.
    """
    path = Path(__file__).resolve().parent / "assets" / "hero.png"
    if path.exists():
        pixmap = QPixmap(str(path))
        if not pixmap.isNull():
            return pixmap.scaled(size, size, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation)
    return icons.logo_round_pixmap(size)


def _relative(when: str) -> str:
    try:
        stamp = datetime.datetime.strptime((when or "").strip()[:16], "%Y-%m-%d %H:%M")
    except Exception:
        return ""
    minutes = int((datetime.datetime.now() - stamp).total_seconds() // 60)
    if minutes < 1:
        return "الآن"
    if minutes < 60:
        return f"من {minutes} دقيقة"
    hours = minutes // 60
    if hours < 24:
        return f"من {hours} ساعة"
    return f"من {hours // 24} يوم"


class Gauge(QWidget):
    """A ring with the percentage in the middle and the label under it."""

    def __init__(self, label: str, color: str, parent=None) -> None:
        super().__init__(parent)
        self.label = label
        self.color = QColor(color)
        self.value = None
        self.setMinimumSize(104, 118)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value) -> None:
        self.value = None if value is None or value < 0 else max(0.0, min(100.0, float(value)))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        side = min(self.width(), self.height() - 24)
        box = QRectF((self.width() - side) / 2.0, 2, side, side)
        thickness = max(6.0, side * 0.09)

        painter.setPen(QPen(QColor(theme.PANEL_3), thickness, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(box.adjusted(thickness / 2, thickness / 2,
                                     -thickness / 2, -thickness / 2), 0, 360 * 16)
        if self.value is not None:
            glow = QColor(self.color)
            glow.setAlpha(70)
            painter.setPen(QPen(glow, thickness * 1.8, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(box.adjusted(thickness, thickness, -thickness, -thickness),
                            90 * 16, -int(360 * 16 * self.value / 100.0))
            painter.setPen(QPen(self.color, thickness, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(box.adjusted(thickness / 2, thickness / 2,
                                         -thickness / 2, -thickness / 2),
                            90 * 16, -int(360 * 16 * self.value / 100.0))
            text = "<1%" if 0 < self.value < 1 else f"{self.value:.0f}%"
        else:
            text = "—"

        font = QFont(theme.FONT)
        font.setPixelSize(max(14, int(side * 0.24)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(box, Qt.AlignCenter, text)

        caption = QFont(theme.FONT)
        caption.setPixelSize(11)
        painter.setFont(caption)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(QRectF(0, box.bottom() + 2, self.width(), 18),
                         Qt.AlignHCenter | Qt.AlignTop, self.label)
        painter.end()


class Waveform(QWidget):
    """A still waveform: the same idea as the reference, without animation."""

    HEIGHTS = [8, 14, 22, 30, 18, 26, 34, 20, 12, 24, 32, 26, 16, 22, 30, 18,
               10, 20, 28, 16, 12, 22, 30, 20]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.active = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        color = QColor(theme.ACCENT if not self.active else theme.OK)
        bars = len(self.HEIGHTS)
        gap = 4
        width = max(2.0, (self.width() - gap * (bars - 1)) / bars)
        x = 0.0
        for height in self.HEIGHTS:
            shade = QColor(color)
            shade.setAlpha(200 if height > 22 else 140)
            painter.setBrush(shade)
            painter.drawRoundedRect(QRectF(x, (self.height() - height) / 2.0, width, height),
                                    width / 2.0, width / 2.0)
            x += width + gap
        painter.end()


class Card(QFrame):
    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 14)
        self.body.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("CardTitle")
        header.addWidget(label)
        header.addStretch(1)
        self.header = header
        self.body.addLayout(header)

    def add_side(self, widget) -> None:
        self.header.addWidget(widget)


def _tile(text: str, icon, prompt: str, handler) -> QToolButton:
    button = QToolButton()
    button.setObjectName("Tile")
    button.setText(text)
    button.setIcon(icon)
    button.setIconSize(QSize(24, 24))
    button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
    button.setCursor(Qt.PointingHandCursor)
    button.setMinimumHeight(62)
    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    button.clicked.connect(lambda _=False, p=prompt: handler(p))
    return button


class RailButton(QPushButton):
    def __init__(self, text: str, icon, active: bool = False, parent=None) -> None:
        super().__init__(text, parent)
        self.setObjectName("RailItemActive" if active else "RailItem")
        self.setIcon(icon)
        self.setIconSize(self.iconSize())
        self.setCheckable(True)
        self.setChecked(active)
        self.setFixedHeight(40)
        self.setLayoutDirection(Qt.RightToLeft)
        small = self.font()
        small.setPixelSize(11)
        self.setFont(small)
        self.setCursor(Qt.PointingHandCursor)


class Dashboard(QWidget):
    """The dashboard page: hero, gauges, today, activity, shortcuts, note."""

    def __init__(self, cfg, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setObjectName("Root")
        self.setLayoutDirection(Qt.RightToLeft)
        self._ticks = 0
        self._snapshot = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 14)
        root.setSpacing(10)
        root.addWidget(self._build_topbar())
        content = QHBoxLayout()
        content.setSpacing(14)
        content.addWidget(self._build_hero(), 2)
        content.addLayout(self._build_grid(), 5)
        root.addLayout(content, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

    # ----------------------------------------------------------------- topbar
    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(8)

        self.state_chip = QLabel("●  متصل")
        self.state_chip.setObjectName("ChipOk")
        layout.addWidget(self.state_chip)

        self.front_chip = QLabel("")
        self.front_chip.setObjectName("Hint")
        layout.addWidget(self.front_chip)
        layout.addStretch(1)

        self.sound_button = QPushButton("🔊")
        self.sound_button.setObjectName("Ghost")
        self.sound_button.setFixedSize(34, 30)
        self.sound_button.setToolTip("الصوت")
        self.sound_button.clicked.connect(self._toggle_sound)
        layout.addWidget(self.sound_button)

        gear = QPushButton("⚙")
        gear.setObjectName("Ghost")
        gear.setFixedSize(34, 30)
        gear.setToolTip("الإعدادات")
        gear.clicked.connect(self._open_settings)
        layout.addWidget(gear)
        return bar

    def _toggle_sound(self) -> None:
        muted = not bool(self.cfg.get("muted"))
        self.cfg.set("muted", muted)
        self.sound_button.setText("🔇" if muted else "🔊")
        self.sound_button.setToolTip("الصوت مقفول" if muted else "الصوت")

    def _open_settings(self) -> None:
        host = self.parent()
        if hasattr(host, "open_settings"):
            host.open_settings()

    # ------------------------------------------------------------------ hero
    def _build_hero(self) -> QWidget:
        hero = QFrame()
        hero.setObjectName("Card")
        layout = QVBoxLayout(hero)
        layout.setContentsMargins(16, 22, 16, 16)
        layout.setSpacing(10)
        layout.addStretch(1)

        logo = QLabel()
        logo.setFixedSize(132, 132)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(hero_pixmap(132))
        layout.addWidget(logo, 0, Qt.AlignHCenter)

        name = QLabel("Jarvis")
        name.setObjectName("DialogTitle")
        name.setAlignment(Qt.AlignCenter)
        layout.addWidget(name)

        subtitle = QLabel("إزاي أقدر أساعدك النهاردة؟")
        subtitle.setObjectName("Hint")
        subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(subtitle)

        self.wave = Waveform()
        layout.addWidget(self.wave)

        self.listen_button = QPushButton("🎙  بسمعك… قول «يا جارفيس»")
        self.listen_button.setObjectName("Primary")
        self.listen_button.setMinimumHeight(46)
        self.listen_button.clicked.connect(self._start_listening)
        layout.addWidget(self.listen_button)

        self.hero_status = QLabel("جاهز")
        self.hero_status.setObjectName("Hint")
        self.hero_status.setAlignment(Qt.AlignCenter)
        self.hero_status.setWordWrap(True)
        layout.addWidget(self.hero_status)

        layout.addStretch(1)
        return hero

    # ------------------------------------------------------------------ grid
    def _build_grid(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(14)
        grid.setContentsMargins(0, 0, 0, 0)

        # system status
        status = Card("حالة الجهاز")
        self.cpu_gauge = Gauge("المعالج", theme.ACCENT)
        self.ram_gauge = Gauge("الرام", theme.OK)
        self.gpu_gauge = Gauge("الكارت", theme.ACCENT_2)
        gauges = QHBoxLayout()
        gauges.setSpacing(4)
        for gauge in (self.cpu_gauge, self.ram_gauge, self.gpu_gauge):
            gauges.addWidget(gauge)
        status.body.addLayout(gauges)
        self.temp_row = QLabel("…")
        self.temp_row.setObjectName("Hint")
        self.temp_row.setWordWrap(True)
        status.body.addWidget(self.temp_row)
        status.body.addStretch(1)
        grid.addWidget(status, 0, 0)

        # quick actions
        quick = Card("إجراءات سريعة")
        actions = QGridLayout()
        actions.setSpacing(8)
        entries = [("فتح VS Code", "افتح VS Code", icons.code_icon),
                   ("فتح المتصفح", "افتح المتصفح", icons.browser_icon),
                   ("شغّل موسيقى", "شغّل سبوتيفاي", icons.music_icon),
                   ("لقطة شاشة", "خد لقطة شاشة وقوللي فيها إيه", icons.camera_icon),
                   ("اقفل الجهاز", "اقفل الجهاز", icons.lock_icon),
                   ("قائمة الطاقة", "أعد تشغيل الجهاز", icons.power_icon)]
        for index, (label, prompt, maker) in enumerate(entries):
            button = _tile(label, maker(24), prompt, self._ask)
            actions.addWidget(button, index // 2, index % 2)
        quick.body.addLayout(actions)
        quick.body.addStretch(1)
        grid.addWidget(quick, 0, 1)

        # today
        today = Card("النهاردة")
        today_row = QHBoxLayout()
        today_row.setSpacing(12)
        date_block = QVBoxLayout()
        date_block.setSpacing(0)
        self.day_label = QLabel("—")
        self.day_label.setObjectName("DayNumber")
        self.month_label = QLabel("")
        self.month_label.setObjectName("Hint")
        self.weekday_label = QLabel("")
        self.weekday_label.setObjectName("Time")
        for widget in (self.day_label, self.month_label, self.weekday_label):
            date_block.addWidget(widget)
        date_block.addStretch(1)
        today_row.addLayout(date_block, 0)
        self.task_box = QVBoxLayout()
        self.task_box.setSpacing(4)
        today_row.addLayout(self.task_box, 1)
        today.body.addLayout(today_row)
        today.body.addStretch(1)
        grid.addWidget(today, 1, 0)

        # recent activity
        activity = Card("آخر الشغل")
        self.activity_box = QVBoxLayout()
        self.activity_box.setSpacing(6)
        activity.body.addLayout(self.activity_box)
        activity.body.addStretch(1)
        grid.addWidget(activity, 1, 1)

        # features
        features = Card("المميزات")
        row = QGridLayout()
        row.setSpacing(8)
        for index, (label, prompt, maker) in enumerate(
                (("بحث", "ابحث عن ", icons.search_icon),
                 ("ملفات", "وريني الملفات اللي على الديسكتوب", icons.folder_icon),
                 ("تقويم", "عندي إيه في التقويم النهاردة", icons.calendar_icon),
                 ("مهام", "وريني مهام النهاردة", icons.tasks_icon),
                 ("وورد", "اعمل ملف وورد فيه ", icons.doc_icon))):
            button = _tile(label, maker(24), prompt, self._ask)
            row.addWidget(button, index // 3, index % 3)
        features.body.addLayout(row)
        features.body.addStretch(1)
        grid.addWidget(features, 2, 0)

        # quick note
        note = Card("ملاحظة سريعة")
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("اكتب حاجة تفتكرها، وجارفيس يحفظها لك.")
        self.note.setFixedHeight(74)
        save = QPushButton("احفظ")
        save.setObjectName("Primary")
        save.clicked.connect(self._save_note)
        note.body.addWidget(self.note)
        note.body.addStretch(1)
        note.body.addWidget(save)
        grid.addWidget(note, 2, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        grid.setRowStretch(2, 1)
        return grid

    # --------------------------------------------------------------- actions
    def _start_listening(self) -> None:
        host = self.parent()
        if hasattr(host, "show_chat"):
            host.show_chat()
        if hasattr(host, "start_listening"):
            host.start_listening()

    def _ask(self, prompt: str) -> None:
        host = self.parent()
        if hasattr(host, "submit"):
            host.show_chat()
            host.show_window()
            if prompt.endswith(" "):
                host.input.setText(prompt)
                host.input.setFocus()
            else:
                host.input.setText("")
                host.submit(prompt)

    def _save_note(self) -> None:
        text = self.note.toPlainText().strip()
        if not text:
            return
        try:
            config_module.add_fact("ملاحظة: " + text)
            self.note.clear()
            self.note.setPlaceholderText("اتحفظت ✓")
        except Exception:
            self.note.setPlaceholderText("مقدرتش أحفظ الملاحظة")

    # -------------------------------------------------------------- refresh
    def refresh(self) -> None:
        self._ticks += 1
        try:
            self._snapshot = assistant.system_snapshot()
        except Exception:
            self._snapshot = {}
        snap = self._snapshot
        self.cpu_gauge.set_value(snap.get("cpu"))
        self.ram_gauge.set_value(snap.get("ram"))
        self.gpu_gauge.set_value(snap.get("gpu"))

        parts = []
        if snap.get("cpu_temp") is not None:
            parts.append(f"حرارة المعالج {snap['cpu_temp']}°")
        if snap.get("gpu_temp") is not None:
            parts.append(f"حرارة الكارت {snap['gpu_temp']}°")
        if snap.get("ram_total"):
            parts.append(f"الرام {snap.get('ram_used', 0):.1f} من "
                         f"{snap.get('ram_total', 0):.1f} جيجا")
        if snap.get("disk_total"):
            parts.append(f"فاضي {snap.get('disk_free', 0):.0f} جيجا")
        self.temp_row.setText("  •  ".join(parts) or "…")

        today = datetime.date.today()
        months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
                  "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
        weekdays = ["الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد"]
        self.day_label.setText(str(today.day))
        self.month_label.setText(f"{months[today.month - 1]} {today.year}")
        self.weekday_label.setText(weekdays[today.weekday()])
        self._fill_tasks()
        self._fill_activity()
        try:
            ready = bool((self.cfg.get("groq_key") or "").strip()
                         or (self.cfg.get("gemini_key") or "").strip())
            self.hero_status.setText("متصل وجاهز" if ready
                                     else "محتاج مفتاح — افتح الإعدادات ⚙")
            self.state_chip.setText("●  متصل" if ready else "●  محتاج مفتاح")
            self.state_chip.setObjectName("ChipOk" if ready else "ChipWarn")
            self.state_chip.setStyleSheet("")
            self.state_chip.style().unpolish(self.state_chip)
            self.state_chip.style().polish(self.state_chip)
            front = (snap.get("front") or "").strip()
            self.front_chip.setText(f"قاعد على {front}" if front else "")
        except Exception:
            pass

    def _fill_tasks(self) -> None:
        while self.task_box.count():
            item = self.task_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        try:
            tasks = assistant.today_tasks(self.cfg)
        except Exception:
            tasks = []
        if not tasks:
            hint = QLabel("مفيش مهام مسجلة للنهاردة.")
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            self.task_box.addWidget(hint)
            return
        for task in tasks[:4]:
            mark = "☑" if task.get("done") else "☐"
            label = QLabel(f"{mark}  {task.get('title', '')}")
            label.setObjectName("Hint" if task.get("done") else "")
            self.task_box.addWidget(label)

    def _fill_activity(self) -> None:
        while self.activity_box.count():
            item = self.activity_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        try:
            recent = config_module.recent_activity(3)
        except Exception:
            recent = []
        if not recent:
            empty = QLabel("لسه مفيش حاجة.")
            empty.setObjectName("Hint")
            self.activity_box.addWidget(empty)
            return
        for item in reversed(recent):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            text = QLabel((item.get("text") or "")[:70])
            text.setObjectName("Hint")
            text.setWordWrap(True)
            when = QLabel(_relative(item.get("at", "")))
            when.setObjectName("Time")
            row_layout.addWidget(text, 1)
            row_layout.addWidget(when, 0, Qt.AlignTop)
            self.activity_box.addWidget(row)
