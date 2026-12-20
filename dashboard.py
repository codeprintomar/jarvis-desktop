"""The dashboard: one screen that shows the machine, the day, and the work.

Same structure as the reference he sent - side rail, main column, right column of
cards - but built flat and calm in the CodePrint palette so it stays quick on a
4 GB laptop: no avatar art, no animation, only a light glow on the gauges.
"""
from __future__ import annotations

import datetime

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

import assistant
import config as config_module
import icons
import theme


def _relative(when: str) -> str:
    """'من ٥ دقايق' from a stored 'YYYY-MM-DD HH:MM' stamp."""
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
    """A ring with the percentage in the middle and a label under it."""

    def __init__(self, label: str, color: str, parent=None) -> None:
        super().__init__(parent)
        self.label = label
        self.color = QColor(color)
        self.value = None
        self.setMinimumSize(112, 126)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value) -> None:
        self.value = None if value is None or value < 0 else max(0.0, min(100.0, float(value)))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        side = min(self.width(), self.height() - 26)
        box = QRectF((self.width() - side) / 2.0, 4, side, side)
        thickness = max(6.0, side * 0.09)

        # the track
        painter.setPen(QPen(QColor(theme.PANEL_3), thickness, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(box.adjusted(thickness / 2, thickness / 2,
                                     -thickness / 2, -thickness / 2), 0, 360 * 16)

        if self.value is not None:
            # a soft glow under the ring, then the ring itself
            glow = QColor(self.color)
            glow.setAlpha(70)
            painter.setPen(QPen(glow, thickness * 1.8, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(box.adjusted(thickness, thickness, -thickness, -thickness),
                            90 * 16, -int(360 * 16 * self.value / 100.0))
            painter.setPen(QPen(self.color, thickness, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(box.adjusted(thickness / 2, thickness / 2,
                                         -thickness / 2, -thickness / 2),
                            90 * 16, -int(360 * 16 * self.value / 100.0))
            text = f"{self.value:.0f}%"
        else:
            text = "—"

        font = QFont(theme.FONT)
        font.setPixelSize(max(15, int(side * 0.24)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(box, Qt.AlignCenter, text)

        caption = QFont(theme.FONT)
        caption.setPixelSize(11)
        painter.setFont(caption)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(QRectF(0, box.bottom() + 4, self.width(), 18),
                         Qt.AlignHCenter | Qt.AlignTop, self.label)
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


class RailItem(QPushButton):
    def __init__(self, text: str, icon, active: bool = False, parent=None) -> None:
        super().__init__(text, parent)
        self.setObjectName("RailItemActive" if active else "RailItem")
        self.setIcon(icon)
        self.setIconSize(self.iconSize().expandedTo(self.iconSize()))
        self.setCheckable(True)
        self.setChecked(active)
        self.setCursor(Qt.PointingHandCursor)


class Dashboard(QWidget):
    """The dashboard page: machine, day, and work, laid out like the reference."""

    def __init__(self, cfg, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setObjectName("Root")
        self.setLayoutDirection(Qt.RightToLeft)
        self._ticks = 0
        self._snapshot = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_topbar())

        body = QHBoxLayout()
        body.setContentsMargins(14, 14, 14, 14)
        body.setSpacing(14)
        body.addWidget(self._build_main(), 3)
        body.addWidget(self._build_side(), 2)
        holder = QWidget()
        holder.setLayout(body)
        root.addWidget(holder, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

    # ------------------------------------------------------------- pieces
    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("Header")
        bar.setFixedHeight(56)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(10)

        title = QLabel("Jarvis")
        title.setObjectName("Title")
        row.addWidget(title)
        self.status_chip = QLabel("متصل")
        self.status_chip.setObjectName("ChipAccent")
        row.addWidget(self.status_chip)
        row.addStretch(1)
        version = QLabel(f"v{config_module.VERSION}")
        version.setObjectName("Chip")
        row.addWidget(version)
        settings = QPushButton()
        settings.setObjectName("Icon")
        settings.setIcon(icons.gear_icon(28))
        settings.setFixedSize(34, 34)
        settings.setToolTip("الإعدادات")
        settings.clicked.connect(self._open_settings)
        row.addWidget(settings)
        return bar

    def _build_rail_old(self) -> QWidget:
        rail = QFrame()
        rail.setObjectName("Sidebar")
        rail.setFixedWidth(168)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(6)

        logo = QLabel()
        logo.setObjectName("SidebarLogo")
        logo.setFixedSize(42, 42)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(icons.logo_pixmap(42))
        layout.addWidget(logo, 0, Qt.AlignHCenter)
        layout.addSpacing(6)

        items = [("لوحة التحكم", icons.grid_icon(28), True, None),
                 ("المهام النهاردة", icons.chat_icon(28), False, "وريني مهام النهاردة"),
                 ("بحث ذكي", icons.monitor_icon(28), False, "ابحث عن "),
                 ("ملف وورد", icons.send_icon(28), False, "اعمل ملف وورد فيه "),
                 ("الملفات", icons.gear_icon(28), False, "__files__"),
                 ("الإعدادات", icons.gear_icon(28), False, "__settings__")]
        for text, icon, active, action in items:
            button = RailItem(text, icon, active)
            button.setFixedHeight(40)
            button.setLayoutDirection(Qt.RightToLeft)
            if action:
                button.clicked.connect(
                    lambda _=False, a=action: self._rail_action(a))
            layout.addWidget(button)
        layout.addStretch(1)
        return rail

    def _build_main(self) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # system status
        status = Card("حالة الجهاز")
        self.cpu_gauge = Gauge("المعالج", theme.ACCENT)
        self.ram_gauge = Gauge("الرام", theme.OK)
        self.gpu_gauge = Gauge("الكارت", theme.ACCENT_2)
        gauges = QHBoxLayout()
        gauges.setSpacing(6)
        for gauge in (self.cpu_gauge, self.ram_gauge, self.gpu_gauge):
            gauges.addWidget(gauge)
        status.body.addLayout(gauges)
        self.temp_row = QLabel("…")
        self.temp_row.setObjectName("Hint")
        status.body.addWidget(self.temp_row)
        layout.addWidget(status)

        # today
        today = Card("النهاردة")
        self.date_label = QLabel("")
        self.date_label.setObjectName("Title")
        today.body.addWidget(self.date_label)
        self.task_box = QVBoxLayout()
        self.task_box.setSpacing(4)
        today.body.addLayout(self.task_box)
        layout.addWidget(today)

        # shortcuts
        shortcuts = Card("اختصارات")
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, prompt in (("بحث ذكي", "ابحث عن "),
                             ("مهام النهاردة", "وريني مهام النهاردة"),
                             ("ملف وورد", "اعمل ملف وورد فيه "),
                             ("حالة الجهاز", "الجهاز عامل إيه")):
            button = QPushButton(text)
            button.setMinimumHeight(52)
            button.clicked.connect(lambda _=False, p=prompt: self._ask(p))
            row.addWidget(button)
        shortcuts.body.addLayout(row)
        layout.addWidget(shortcuts)

        programs = Card("البرامج المفتوحة")
        self.programs_label = QLabel("…")
        self.programs_label.setObjectName("Hint")
        self.programs_label.setWordWrap(True)
        programs.body.addWidget(self.programs_label)
        layout.addWidget(programs)
        layout.addStretch(1)
        return column

    def _build_side(self) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        activity = Card("آخر الشغل")
        self.activity_box = QVBoxLayout()
        self.activity_box.setSpacing(6)
        activity.body.addLayout(self.activity_box)
        layout.addWidget(activity, 3)

        note = Card("ملاحظة سريعة")
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("اكتب حاجة تفتكرها، وجارفيس يحفظها لك.")
        self.note.setFixedHeight(84)
        save = QPushButton("احفظ")
        save.setObjectName("Primary")
        save.clicked.connect(self._save_note)
        note.body.addWidget(self.note)
        note.body.addWidget(save)
        layout.addWidget(note, 1)
        layout.addStretch(1)
        return column

    # -------------------------------------------------------------- actions
    def _ask(self, prompt: str) -> None:
        host = self.parent()
        if hasattr(host, "submit"):
            host.show_chat()
            host.show_window()
            host.input.setText(prompt)
            host.input.setFocus()
            if not prompt.endswith(" "):
                host.submit(prompt)

    def _rail_action(self, action: str) -> None:
        if action == "__settings__":
            self._open_settings()
        elif action == "__files__":
            import os
            try:
                os.startfile(str(config_module.data_dir()))
            except Exception:
                pass
        else:
            self._ask(action)

    def _open_settings(self) -> None:
        host = self.parent()
        if hasattr(host, "open_settings"):
            host.open_settings()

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
            parts.append(f"فاضي على القرص {snap.get('disk_free', 0):.0f} جيجا")
        if snap.get("front"):
            parts.append(f"قدامك: {snap['front'][:40]}")
        self.temp_row.setText("  •  ".join(parts) or "…")

        self.date_label.setText(
            datetime.datetime.now().strftime("%d %B %Y").replace(
                datetime.datetime.now().strftime("%B"), self._month_name()))
        self._fill_tasks()
        self._fill_activity()
        try:
            self.programs_label.setText(assistant.open_apps(6))
        except Exception:
            self.programs_label.setText("مش قادر أشوف البرامج.")
        try:
            provider = self.cfg.get("provider", "auto")
            ready = bool((self.cfg.get("groq_key") or "").strip()
                         or (self.cfg.get("gemini_key") or "").strip())
            self.status_chip.setText(("متصل • " + str(provider)) if ready else "محتاج مفتاح ⚙")
        except Exception:
            pass

    def _month_name(self) -> str:
        months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
                  "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
        return months[datetime.date.today().month - 1]

    def _fill_tasks(self) -> None:
        while self.task_box.count():
            item = self.task_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        tasks = []
        try:
            tasks = assistant.today_tasks(self.cfg)
        except Exception:
            tasks = []
        if not tasks:
            hint = QLabel("مفيش مهام متسجلة للنهاردة — قوللي «ضيف مهمة» وأنا أسجّلها.")
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            self.task_box.addWidget(hint)
            return
        for task in tasks:
            mark = "☑" if task.get("done") else "☐"
            label = QLabel(f"{mark}  {task.get('title', '')}")
            label.setObjectName("Hint" if task.get("done") else "")
            self.task_box.addWidget(label)

    def _fill_activity(self) -> None:
        while self.activity_box.count():
            item = self.activity_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        try:
            recent = config_module.recent_activity(5)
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
