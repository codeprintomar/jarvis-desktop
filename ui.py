"""The window: one chat, one microphone, one screen button.

Nothing here talks to a model directly. The heavy work runs on a worker thread
so the window never freezes while an answer is on its way.
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path

from PyQt5.QtCore import (QEvent, QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl,
                          pyqtSignal)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QComboBox, QDialog,
                              QFileDialog, QStackedWidget,
                             QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                             QMessageBox, QPushButton, QScrollArea, QSizePolicy,
                             QSystemTrayIcon, QTextBrowser, QVBoxLayout, QWidget)

import icons
import theme
from orb import STATE_LABELS, StatusOrb
from brain import Brain, BrainError
import config
from config import APP_NAME, VERSION, Config, base_dir, log
from voice import Speaker, has_arabic, listen


MAX_PARALLEL_ASKS = 6
ASK_TIMEOUT_MS = 180_000


# --------------------------------------------------------------------- worker

class AskWorker(QThread):
    """One question in its own thread. The id travels with every signal, so two
    answers running at the same time can never write into each other's bubble."""
    done = pyqtSignal(str, dict)
    status = pyqtSignal(str, str)
    delta = pyqtSignal(str, str)

    def __init__(self, brain: Brain, text: str, screen: bool = False,
                 ask_id: str = "") -> None:
        super().__init__()
        self.brain = brain
        self.text = text
        self.screen = screen
        self.ask_id = ask_id

    def run(self) -> None:
        try:
            result = self.brain.ask(self.text, screen_hint=self.screen,
                                    on_delta=lambda chunk: self.delta.emit(self.ask_id, chunk),
                                    on_status=lambda text: self.status.emit(self.ask_id, text))
        except BrainError as exc:
            result = {"text": str(exc), "images": [], "ms": 0, "error": True}
        except Exception as exc:                       # never lose the window
            import traceback
            log("ask failed: " + traceback.format_exc())
            result = {"text": f"حصلت مشكلة: {exc}", "images": [], "ms": 0, "error": True}
        self.done.emit(self.ask_id, result)


class ListenWorker(QThread):
    heard = pyqtSignal(str)

    def __init__(self, groq_key: str, stop_event=None, max_seconds: float = 12.0) -> None:
        super().__init__()
        self.groq_key = groq_key
        self.stop_event = stop_event
        self.max_seconds = max_seconds

    def run(self) -> None:
        try:
            text = listen(self.groq_key, max_seconds=self.max_seconds,
                          stop_event=self.stop_event)
        except Exception as exc:
            log(f"listen failed: {exc}")
            text = ""
        self.heard.emit(text)


class PushToTalk:
    """Hold Ctrl+Alt together, speak, let go and it sends.

    A modifier-only shortcut cannot come from the usual hotkey parser - that one
    only fires when a normal key completes the combination - so this reads the
    raw key stream. Any real key pressed while both modifiers are down cancels
    it, which keeps Ctrl+Alt+Space and Ctrl+Alt+S working exactly as before.
    """

    CTRL = ("ctrl", "ctrl_l", "ctrl_r")
    ALT = ("alt", "alt_l", "alt_r")

    def __init__(self, on_start, on_stop, hold_seconds: float = 0.25) -> None:
        self.on_start = on_start
        self.on_stop = on_stop
        self.hold_seconds = hold_seconds
        self._ctrl = False
        self._alt = False
        self._other = False
        self._capturing = False
        self._timer = None
        self._listener = None

    # -- pynput
    @staticmethod
    def _is(key, names) -> bool:
        from pynput import keyboard
        return any(getattr(keyboard.Key, name, None) == key for name in names)

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except ImportError:
            log("pynput missing: push-to-talk off")
            return False
        try:
            self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as exc:
            log(f"push-to-talk failed: {exc}")
            return False

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    # -- state
    def _press(self, key) -> None:
        if self._is(key, self.CTRL):
            if self._ctrl:
                return                    # auto-repeat
            self._ctrl = True
        elif self._is(key, self.ALT):
            if self._alt:
                return
            self._alt = True
        else:
            self._other = True
            if self._capturing:           # he pressed something else: not talking
                self._cancel()
            return
        self._evaluate()

    def _release(self, key) -> None:
        if self._is(key, self.CTRL):
            self._ctrl = False
        elif self._is(key, self.ALT):
            self._alt = False
        if self._capturing and not (self._ctrl and self._alt):
            self._capturing = False
            self._cancel_timer()
            log("push-to-talk: released")
            self.on_stop()
        if not self._ctrl and not self._alt:
            self._other = False
            self._cancel_timer()

    def _evaluate(self) -> None:
        if not (self._ctrl and self._alt) or self._other or self._capturing:
            return
        if self._timer is not None:
            return
        self._timer = threading.Timer(self.hold_seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        self._timer = None
        if not (self._ctrl and self._alt) or self._other or self._capturing:
            return
        self._capturing = True
        log("push-to-talk: listening")
        self.on_start()

    def _cancel(self) -> None:
        if self._capturing:
            self._capturing = False
            self._cancel_timer()
            self.on_stop(cancelled=True)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


class TestWorker(QThread):
    result = pyqtSignal(str)

    def __init__(self, brain: Brain) -> None:
        super().__init__()
        self.brain = brain

    def run(self) -> None:
        try:
            answer = self.brain.ask("قول كلمة واحدة بس: تمام")
            text = (answer.get("text") or "").strip()
            first = answer.get("ttft_ms") or 0
            total = answer.get("total_ms") or answer.get("ms") or 0
            usage = answer.get("usage") or {}
            detail = ("موديل {} • {} حرف • finish={} • tokens {}/{}".format(
                answer.get("model") or "?",
                len(text),
                answer.get("finish_reason") or "-",
                usage.get("prompt_tokens", usage.get("promptTokenCount", "-")),
                usage.get("completion_tokens", usage.get("candidatesTokenCount", "-"))))
            if not text:
                line = "مش شغال ❌ الموديل رجع رد فاضي — " + detail
            else:
                line = (f"شغال ✅ «{text[:40]}» — أول كلمة {first / 1000:.1f}s، "
                        f"الإجابة {total / 1000:.1f}s\n{detail}")
        except BrainError as exc:
            line = "مش شغال ❌  " + str(exc)[:300]
        except Exception as exc:
            line = f"مش شغال ❌  {exc}"
        log("connection test: " + line.replace("\n", " | "))
        self.result.emit(line)


# ---------------------------------------------------------------------- pieces

class Bubble(QFrame):
    """One message. Keeps the text so it can be updated while it streams in."""

    def __init__(self, text: str, kind: str = "bot", parent=None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._raw = text or ""
        self.setObjectName({"user": "BubbleUser", "tool": "BubbleTool"}.get(kind, "BubbleBot"))
        rtl = has_arabic(self._raw)
        self._label = QLabel(self._raw)
        self._label.setTextFormat(Qt.PlainText)
        self._label.setWordWrap(True)
        self._label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._label.setLayoutDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        self._label.setAlignment((Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignTop)
        self._time = QLabel(datetime.datetime.now().strftime("%H:%M"))
        self._time.setObjectName("Time")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(self._label)
        if kind != "tool":
            self._time.setVisible(bool(self._raw.strip()))
            layout.addWidget(self._time, 0,
                             Qt.AlignLeft if kind != "user" else Qt.AlignRight)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("دوس على الرسالة تشوفها كاملة")
        self._resize_to_text()

    def _resize_to_text(self) -> None:
        probe = QFont(theme.FONT)
        probe.setPixelSize(14)
        metrics = QFontMetrics(probe)
        width = metrics.boundingRect(0, 0, 340, 10000, Qt.TextWordWrap,
                                     self._raw or " ").width()
        self._label.setFixedWidth(max(90, min(380, width + 34)))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._raw.strip():
            BubbleDetail(self._raw, self).exec_()
        super().mouseReleaseEvent(event)

    def set_text(self, text: str) -> None:
        """The one method the streaming code needs: replace the visible text."""
        self._raw = text or ""
        if getattr(self, "_time", None) is not None:
            self._time.setVisible(bool(self._raw.strip()))
        rtl = has_arabic(self._raw)
        self._label.setLayoutDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        self._label.setAlignment((Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignTop)
        self._label.setText(self._raw)
        self._resize_to_text()
        self.updateGeometry()


class BubbleDetail(QDialog):
    """The whole answer, readable, when the bubble is too small for it."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("الرسالة كاملة")
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(620, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        viewer = QTextBrowser()
        viewer.setPlainText(text)
        viewer.setLayoutDirection(Qt.RightToLeft if has_arabic(text) else Qt.LeftToRight)
        layout.addWidget(viewer, 1)
        buttons = QHBoxLayout()
        copy = QPushButton("انسخ النص")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
        close = QPushButton("تمام")
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(copy)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)


class ChatArea(QScrollArea):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Chat")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._body.setObjectName("ChatBody")
        self._layout = QVBoxLayout(self._body)
        self._layout.setContentsMargins(16, 18, 16, 16)
        self._layout.setSpacing(12)
        self._layout.addStretch(1)
        self.setWidget(self._body)

    def add(self, text: str, kind: str = "bot") -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        bubble = Bubble(text, kind)
        if kind == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(bubble)
        else:
            row_layout.addWidget(bubble)
            row_layout.addStretch(1)
        bubble.row = row
        self._layout.insertWidget(self._layout.count() - 1, row)
        QTimer.singleShot(30, self.scroll_bottom)
        return bubble

    def remove(self, item) -> None:
        row = getattr(item, "row", item)
        if row is not None:
            self._layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()

    def clear_all(self) -> None:
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()              # deleteLater is deferred; hide now
                widget.setParent(None)
                widget.deleteLater()

    def scroll_bottom(self) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())


class ConfirmDialog(QDialog):
    def __init__(self, reason: str, command: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("تأكيد تنفيذ أمر خطير")
        self.setMinimumWidth(470)
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("وقفة أمان")
        title.setStyleSheet("font-size:16px; font-weight:700;")
        layout.addWidget(title)

        body = QLabel(f"الأمر ده ممكن يكون خطير ({reason}). متأكد إنك عايز تنفّذه؟")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignRight)
        body.setStyleSheet("font-size:12px;")
        layout.addWidget(body)

        command_label = QLabel(command)
        command_label.setWordWrap(True)
        command_label.setLayoutDirection(Qt.LeftToRight)
        command_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        command_label.setStyleSheet(
            f"background: {theme.PANEL_2}; border: 1px solid {theme.BORDER}; "
            "border-radius: 8px; padding: 10px; font-family: Consolas, monospace; "
            "font-size: 12px;")
        layout.addWidget(command_label)

        hint = QLabel("لو مش متأكد، اختار «لأ».")
        hint.setObjectName("Hint")
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        yes_button = QPushButton("أيوه، نفّذه")
        yes_button.setObjectName("Danger")
        yes_button.clicked.connect(self.accept)
        no_button = QPushButton("لأ، متعملوش")
        no_button.setDefault(True)
        no_button.clicked.connect(self.reject)
        buttons.addStretch(1)
        buttons.addWidget(yes_button)
        buttons.addWidget(no_button)
        layout.addLayout(buttons)


class PairDialog(QDialog):
    """Shown when an unknown Telegram chat tries to talk to Jarvis."""

    def __init__(self, chat_id: str, label: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("شات تليجرام جديد")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(440)
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("شات تليجرام بيحاول يكلم جارفيس")
        title.setStyleSheet("font-size:16px; font-weight:700;")
        layout.addWidget(title)

        body = QLabel(f"الاسم: {label}\nالشات: {chat_id}\n\nلو ده انت، اضغط «أيوه ده أنا» "
                      "وهيبقى ده الشات الوحيد المسموح. لو مش انت، ارفضه.\n"
                      "لو قفلت الرسالة من غير ما ترد، الشات بيفضل مستني موافقة وممكن "
                      "توافق عليه بعدين من الإعدادات ← تيليجرام.")
        body.setWordWrap(True)
        body.setStyleSheet("font-size:12px;")
        layout.addWidget(body)

        buttons = QHBoxLayout()
        no_button = QPushButton("لأ، ارفضه")
        no_button.setDefault(True)
        no_button.clicked.connect(self.reject)
        yes_button = QPushButton("أيوه ده أنا")
        yes_button.setObjectName("Primary")
        yes_button.clicked.connect(self.accept)
        buttons.addWidget(no_button)
        buttons.addStretch(1)
        buttons.addWidget(yes_button)
        layout.addLayout(buttons)


def CommandCenter(cfg, parent=None):
    """The dashboard lives in its own module so this file stays readable."""
    from dashboard import Dashboard
    return Dashboard(cfg, parent)


class SettingsDialog(QDialog):
    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("إعدادات Jarvis")
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setMinimumWidth(520)
        self.resize(560, 760)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        header.setObjectName("Header")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(20, 16, 20, 14)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        title = QLabel("الإعدادات")
        title.setObjectName("DialogTitle")
        intro = QLabel("كله مجاني — إيميل بس، من غير أي كارت بنك. مفتاح واحد على الأقل.")
        intro.setObjectName("Hint")
        heading.addWidget(title)
        heading.addWidget(intro)
        header_row.addLayout(heading)
        header_row.addStretch(1)
        version = QLabel(f"v{VERSION}")
        version.setObjectName("ChipAccent")
        header_row.addWidget(version, 0, Qt.AlignTop)
        outer.addWidget(header)

        body = QWidget()
        body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        card = self._card(layout, "المفاتيح", "Groq أسرع للكلام، وGemini بيشوف الصور والشاشة.")
        gemini_row = QHBoxLayout()
        self.gemini = QLineEdit(cfg.get("gemini_key"))
        self.gemini.setEchoMode(QLineEdit.Password)
        self.gemini.setPlaceholderText("مفتاح Gemini — AIza…")
        gemini_row.addWidget(self.gemini, 1)
        gemini_link = QPushButton("افتح الصفحة")
        gemini_link.clicked.connect(lambda: self._open("https://aistudio.google.com/app/apikey"))
        gemini_row.addWidget(gemini_link)
        card.addLayout(gemini_row)

        groq_row = QHBoxLayout()
        self.groq = QLineEdit(cfg.get("groq_key"))
        self.groq.setEchoMode(QLineEdit.Password)
        self.groq.setPlaceholderText("مفتاح Groq — gsk_…")
        groq_row.addWidget(self.groq, 1)
        groq_link = QPushButton("افتح الصفحة")
        groq_link.clicked.connect(lambda: self._open("https://console.groq.com/keys"))
        groq_row.addWidget(groq_link)
        card.addLayout(groq_row)

        card = self._card(layout, "الموديلات", "غيّرها لو الشركة غيّرت الأسماء.")
        self.provider = QComboBox()
        self.provider.addItem("تلقائي (الأفضل المتاح)", "auto")
        self.provider.addItem("Gemini", "gemini")
        self.provider.addItem("Groq", "groq")
        index = self.provider.findData(cfg.get("provider", "auto"))
        self.provider.setCurrentIndex(max(0, index))
        card.addWidget(self.provider)
        model_labels = QHBoxLayout()
        gemini_caption = QLabel("موديل Gemini")
        gemini_caption.setObjectName("Hint")
        groq_caption = QLabel("موديل Groq")
        groq_caption.setObjectName("Hint")
        model_labels.addWidget(gemini_caption)
        model_labels.addWidget(groq_caption)
        card.addLayout(model_labels)
        models = QHBoxLayout()
        self.gemini_model = QLineEdit(cfg.get("gemini_model"))
        self.gemini_model.setLayoutDirection(Qt.LeftToRight)
        self.gemini_model.setPlaceholderText("gemini-3.5-flash-lite")
        self.groq_model = QLineEdit(cfg.get("groq_text_model"))
        self.groq_model.setLayoutDirection(Qt.LeftToRight)
        self.groq_model.setPlaceholderText("openai/gpt-oss-120b")
        models.addWidget(self.gemini_model)
        models.addWidget(self.groq_model)
        card.addLayout(models)

        card = self._card(layout, "الصوت", "ElevenLabs — لو فاضي هيستخدم صوت الجهاز.")
        self.eleven_key = QLineEdit(cfg.get("eleven_key"))
        self.eleven_key.setEchoMode(QLineEdit.Password)
        self.eleven_key.setLayoutDirection(Qt.LeftToRight)
        self.eleven_key.setPlaceholderText("xi-api-key")
        self.eleven_voice = QLineEdit(cfg.get("eleven_voice_id"))
        self.eleven_voice.setLayoutDirection(Qt.LeftToRight)
        self.eleven_voice.setPlaceholderText("Voice ID — JBFqnCBsd6RMkjVDRZzb")
        card.addWidget(self.eleven_key)
        card.addWidget(self.eleven_voice)
        try:
            import speech as speech_module
            note = speech_module.status_text(cfg)
        except Exception:
            note = ""
        self.speech_note = QLabel(note)
        self.speech_note.setObjectName("Hint")
        self.speech_note.setWordWrap(True)
        card.addWidget(self.speech_note)

        card = self._card(layout, "الميل", "قراءة بس — كلمة مرور التطبيق من جوجل.")
        self.gmail_address = QLineEdit(cfg.get("gmail_address"))
        self.gmail_address.setLayoutDirection(Qt.LeftToRight)
        self.gmail_address.setPlaceholderText("name@gmail.com")
        self.gmail_password = QLineEdit(cfg.get("gmail_app_password"))
        self.gmail_password.setEchoMode(QLineEdit.Password)
        self.gmail_password.setLayoutDirection(Qt.LeftToRight)
        self.gmail_password.setPlaceholderText("16 حرف من myaccount.google.com/apppasswords")
        card.addWidget(self.gmail_address)
        card.addWidget(self.gmail_password)

        card = self._card(layout, "الربط", "تودوري، كالندر، وتليجرام.")
        self.todoery = QLineEdit(cfg.get("todoery_key"))
        self.todoery.setLayoutDirection(Qt.LeftToRight)
        self.todoery.setPlaceholderText("مفتاح تودوري — إعدادات ← ربط اللابتوب")
        self.calendar = QLineEdit(cfg.get("calendar_ics"))
        self.calendar.setLayoutDirection(Qt.LeftToRight)
        self.calendar.setPlaceholderText("لينك كالندر السري (iCal)")
        self.telegram = QLineEdit(cfg.get("telegram_token"))
        self.telegram.setLayoutDirection(Qt.LeftToRight)
        self.telegram.setPlaceholderText("توكن بوت تليجرام من @BotFather")
        card.addWidget(self.todoery)
        card.addWidget(self.calendar)
        card.addWidget(self.telegram)
        chat_id = str(cfg.get("telegram_chat_id") or "").strip()
        self.chat_label = QLabel("الشات المسموح: " + (chat_id or "لسه مفيش — ابعت للبوت "
                                                      "وبعدها وافق من هنا"))
        self.chat_label.setObjectName("Hint")
        self.chat_label.setWordWrap(True)
        card.addWidget(self.chat_label)
        self.telegram_rows = QVBoxLayout()
        self.telegram_rows.setSpacing(6)
        card.addLayout(self.telegram_rows)
        self._fill_telegram_rows()

        card = self._card(layout, "اختصار الكلام", "امسك الزراير واتكلم، وسيبها لما تخلص.")
        self.hotkey_talk = QLineEdit(cfg.get("hotkey_talk", "Ctrl+Alt"))
        self.hotkey_talk.setLayoutDirection(Qt.LeftToRight)
        self.hotkey_talk.setPlaceholderText("Ctrl+Alt")
        self.ptt_enabled = QCheckBox("امسك Ctrl+Alt واتكلم (سيبهم يبعت)")
        self.ptt_enabled.setChecked(bool(cfg.get("ptt_enabled", True)))
        card.addWidget(self.hotkey_talk)
        card.addWidget(self.ptt_enabled)

        card = self._card(layout, "ملفاتك",
                          "الإعدادات والذاكرة واللوج هنا — بره فولدر التثبيت، "
                          "فالتحديث مش بيلمسهم.")
        path_label = QLabel(str(config.data_dir()))
        path_label.setObjectName("Hint")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_label.setLayoutDirection(Qt.LeftToRight)
        card.addWidget(path_label)
        data_row = QHBoxLayout()
        open_button = QPushButton("افتح الفولدر")
        open_button.clicked.connect(self._open_data_dir)
        backup_button = QPushButton("نسخة احتياطية")
        backup_button.clicked.connect(self._backup)
        restore_button = QPushButton("استرجاع")
        restore_button.clicked.connect(self._restore)
        data_row.addWidget(open_button)
        data_row.addWidget(backup_button)
        data_row.addWidget(restore_button)
        data_row.addStretch(1)
        card.addLayout(data_row)

        card = self._card(layout, "السلوك")
        self.voice_reply = QCheckBox("يرد بالصوت — ملخص قصير بس، والرد كله على الشاشة")
        self.voice_reply.setChecked(bool(cfg.get("voice_reply")))
        self.autostart = QCheckBox("يفتح مع الويندوز ويفضل في التراي")
        self.autostart.setChecked(bool(cfg.get("autostart")))
        self.orb_visible = QCheckBox("الدائرة الصغيرة على الشاشة (بتوريك حالته)")
        self.orb_visible.setChecked(bool(cfg.get("orb_visible")))
        self.close_to_tray = QCheckBox("لما أقفل النافذة يفضل شغال في التراي")
        self.close_to_tray.setChecked(bool(cfg.get("close_to_tray")))
        self.briefing = QCheckBox("ملخص الصباح أول ما أفتح البرنامج")
        self.briefing.setChecked(bool(cfg.get("briefing_on_start")))
        self.reminders = QCheckBox("ينبهني قبل المواعيد ويحذرني لو الجهاز تعبان")
        self.reminders.setChecked(bool(cfg.get("reminders_enabled")))
        self.confirm = QCheckBox("يسألني قبل أي أمر خطير (مقفول دايمًا)")
        self.confirm.setChecked(bool(cfg.get("confirm_dangerous")))
        self.confirm.setEnabled(False)
        for widget in (self.voice_reply, self.autostart, self.orb_visible,
                       self.close_to_tray, self.briefing, self.reminders, self.confirm):
            card.addWidget(widget)

        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)

        footer = QWidget()
        footer.setObjectName("Composer")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(18, 10, 18, 14)
        footer_layout.setSpacing(8)
        self.test_label = QLabel("")
        self.test_label.setObjectName("Hint")
        self.test_label.setWordWrap(True)
        self.test_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        footer_layout.addWidget(self.test_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        test_button = QPushButton("اختبر الاتصال")
        test_button.clicked.connect(self._test)
        cancel = QPushButton("إلغاء")
        cancel.clicked.connect(self.reject)
        save = QPushButton("حفظ")
        save.setObjectName("Primary")
        save.setMinimumWidth(110)
        save.clicked.connect(self._save)
        buttons.addWidget(test_button)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        footer_layout.addLayout(buttons)
        outer.addWidget(footer)

        self._apply_fields()

    def _card(self, parent_layout: QVBoxLayout, title: str, hint: str = "") -> QVBoxLayout:
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 14)
        card_layout.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("CardTitle")
        card_layout.addWidget(heading)
        if hint:
            note = QLabel(hint)
            note.setObjectName("Hint")
            note.setWordWrap(True)
            card_layout.addWidget(note)
        parent_layout.addWidget(card)
        return card_layout

    def _apply_fields(self) -> None:
        if getattr(self, "gemini_model", None) is not None:
            self.cfg.set("gemini_model", self.gemini_model.text().strip() or "gemini-3.5-flash-lite")
            self.cfg.set("groq_text_model", self.groq_model.text().strip() or "openai/gpt-oss-120b")
        if getattr(self, "eleven_key", None) is not None:
            self.cfg.set("eleven_key", self.eleven_key.text().strip())
            self.cfg.set("eleven_voice_id", self.eleven_voice.text().strip())
            self.cfg.set("gmail_address", self.gmail_address.text().strip())
            self.cfg.set("gmail_app_password", self.gmail_password.text().strip())
            self.cfg.set("briefing_on_start", self.briefing.isChecked())
            self.cfg.set("reminders_enabled", self.reminders.isChecked())
        if getattr(self, "hotkey_talk", None) is not None:
            self.cfg.set("hotkey_talk", self.hotkey_talk.text().strip() or "Ctrl+Alt")
            self.cfg.set("ptt_enabled", self.ptt_enabled.isChecked())
        if getattr(self, "todoery", None) is not None:
            self.cfg.set("todoery_key", self.todoery.text().strip())
            self.cfg.set("calendar_ics", self.calendar.text().strip())
            self.cfg.set("telegram_token", self.telegram.text().strip())
        self.cfg.set("gemini_key", self.gemini.text().strip())
        self.cfg.set("groq_key", self.groq.text().strip())
        self.cfg.set("provider", self.provider.currentData())

    def _fill_telegram_rows(self) -> None:
        """Every chat that ever wrote, with approve and reject next to it."""
        while self.telegram_rows.count():
            item = self.telegram_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        attempts = [item for item in (self.cfg.get("telegram_pending") or [])
                    if isinstance(item, dict)]
        bound = str(self.cfg.get("telegram_chat_id") or "").strip()
        if not attempts:
            empty = QLabel("لسه مفيش شات جرّب يكلم البوت. ابعت /start للبوت من تليجرام.")
            empty.setObjectName("Hint")
            empty.setWordWrap(True)
            self.telegram_rows.addWidget(empty)
            return
        words = {"pending": "مستني موافقة", "approved": "مقبول", "blocked": "مرفوض"}
        for attempt in reversed(attempts[-8:]):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            status = attempt.get("status") or "pending"
            when = str(attempt.get("at") or "").replace("T", " ")[:16]
            text = (f"{attempt.get('label') or 'بدون اسم'} • {attempt.get('chat_id')} • "
                    f"{when} • {words.get(status, status)}")
            label = QLabel(text)
            label.setObjectName("Hint")
            label.setWordWrap(True)
            row_layout.addWidget(label, 1)
            if status != "approved" or str(attempt.get("chat_id")) != bound:
                yes = QPushButton("وافق")
                yes.clicked.connect(
                    lambda _=False, c=attempt.get("chat_id"): self._approve(c))
                row_layout.addWidget(yes)
            if status != "blocked":
                no = QPushButton("ارفض")
                no.clicked.connect(
                    lambda _=False, c=attempt.get("chat_id"): self._reject(c))
                row_layout.addWidget(no)
            self.telegram_rows.addWidget(row)

    def _host(self):
        parent = self.parent()
        return parent if hasattr(parent, "approve_telegram") else None

    def _approve(self, chat_id) -> None:
        host = self._host()
        if host is not None:
            host.approve_telegram(chat_id)
        self.cfg.load()
        self.chat_label.setText("الشات المسموح: " +
                                str(self.cfg.get("telegram_chat_id") or "—"))
        self._fill_telegram_rows()

    def _reject(self, chat_id) -> None:
        host = self._host()
        if host is not None:
            host.reject_telegram(chat_id)
        self.cfg.load()
        self._fill_telegram_rows()

    def _open_data_dir(self) -> None:
        try:
            import os
            os.startfile(str(config.data_dir()))
        except Exception:
            try:
                import subprocess
                subprocess.Popen(["explorer", str(config.data_dir())])
            except Exception as exc:
                log(f"open data folder failed: {exc}")

    def _backup(self) -> None:
        target, _filter = QFileDialog.getSaveFileName(
            self, "نسخة احتياطية من إعدادات جارفيس",
            str(Path.home() / "jarvis-backup.json"), "JSON (*.json)")
        if not target:
            return
        payload = {"settings": self.cfg.data, "memory": config.load_memory()}
        try:
            Path(target).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
            self.test_label.setText("النسخة الاحتياطية اتحفظت: " + target)
        except Exception as exc:
            self.test_label.setText("مقدرتش أحفظ النسخة: " + str(exc)[:120])

    def _restore(self) -> None:
        source, _filter = QFileDialog.getOpenFileName(
            self, "استرجاع إعدادات جارفيس", str(Path.home()), "JSON (*.json)")
        if not source:
            return
        try:
            payload = json.loads(Path(source).read_text(encoding="utf-8"))
        except Exception as exc:
            self.test_label.setText("الملف مش مقروء: " + str(exc)[:120])
            return
        settings = payload.get("settings") or {}
        for key, value in settings.items():
            if key in config.DEFAULTS:
                self.cfg.set(key, value)
        self.cfg.save()
        memory = payload.get("memory") or {}
        if memory:
            config.save_memory(memory)
        self.test_label.setText("اتسترجع — اقفل الإعدادات وافتحها تاني عشان تشوف القيم.")
        log("settings restored from a backup file")

    def _revoke_chat(self) -> None:
        self.cfg.set("telegram_chat_id", "")
        self.cfg.save()
        self.chat_label.setText("الشات المسموح: اتشال. ابعت للبوت وبعدها وافق هنا.")

    def _open(self, url: str) -> None:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass

    def _test(self) -> None:
        self._apply_fields()
        self.test_label.setText("بجرّب…")
        brain = Brain(self.cfg)
        self.worker = TestWorker(brain)
        self.worker.result.connect(self.test_label.setText)
        self.worker.start()

    def _save(self) -> None:
        try:
            self._apply_fields()
            self.cfg.set("voice_reply", self.voice_reply.isChecked())
            self.cfg.set("autostart", self.autostart.isChecked())
            self.cfg.set("orb_visible", self.orb_visible.isChecked())
            self.cfg.set("close_to_tray", self.close_to_tray.isChecked())
            saved = self.cfg.save()
            if saved is False:
                raise OSError("مقدرتش أكتب ملف الإعدادات جنب البرنامج. "
                              "اتأكد إن الفولدر مش محمي من الكتابة.")
        except Exception as exc:
            log(f"settings save failed: {exc}")
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("الإعدادات")
            box.setText("الإعدادات متحفظتش:\n" + str(exc)[:400])
            box.exec_()
            return
        self.accept()


# ----------------------------------------------------------------- main window

class MainWindow(QWidget):
    hotkey_toggle = pyqtSignal()
    hotkey_screen = pyqtSignal()
    briefing_ready = pyqtSignal(str)
    confirm_requested = pyqtSignal(str, str, object)
    bridge_turn = pyqtSignal(str, str)      # a line from the phone, handed to the GUI thread

    def __init__(self, cfg: Config, headless: bool = False, welcome: bool = True) -> None:
        super().__init__()
        self.cfg = cfg
        self.headless = headless
        self.brain = Brain(cfg, confirm_cb=self.ask_confirm, on_status=self.set_status)
        self.speaker = Speaker(cfg)
        self._busy = False
        self._worker = None
        self._asks = {}
        self._ask_seq = 0
        self._watchdogs = {}
        self._listen_worker = None
        self._hotkey_listener = None
        self._ptt = None
        self._ptt_stop = None
        self._ptt_cancelled = False
        self._tray = None
        self._watch = None
        self._orb_hidden_session = False
        self.bridge = None
        self._from_bridge = False

        self.setWindowTitle(APP_NAME)
        self.setStyleSheet(theme.QSS)
        self.confirm_requested.connect(self.show_confirm)
        self.bridge_turn.connect(self._on_bridge_turn)
        self.setMinimumSize(960, 640)
        self.resize(1200, 760)
        self._build()
        self.status_label.setText(self._ready_text())
        self._place_window()
        self.orb = None
        if not headless:
            self._setup_tray()
            self._setup_hotkeys()
            self._setup_orb()
            self._start_telegram()
            self._start_watch()
            self._start_bridge()
            QTimer.singleShot(1500, self._maybe_briefing)
        self.hotkey_toggle.connect(self.on_hotkey_toggle)
        self.hotkey_screen.connect(self.on_hotkey_screen)

        if not headless and welcome:
            if not self.brain.has_key():
                QTimer.singleShot(400, self.show_welcome)
            else:
                self.add_message("أهلاً يا عمر 👋 أنا جارفيس. اسألني أي حاجة، أو قول "
                                 "«بص على الشاشة» وأنا أقولك فيها إيه.", "bot")

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        theme.install_fonts()
        self.setObjectName("Root")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QStackedWidget()
        self.dashboard_page = None
        try:
            from dashboard import Dashboard
            self.dashboard_page = Dashboard(self.cfg, self)
        except Exception as exc:
            log(f"dashboard page failed: {exc}")
        self.chat_page = self._build_chat_page()
        self.tools_page = self._build_tools_page()
        self.files_page = self._build_files_page()
        self.apps_page = self._build_apps_page()
        self.automation_page = self._build_automation_page()
        self.about_page = self._build_about_page()

        outer.addWidget(self._build_rail())
        pages = [self.dashboard_page, self.chat_page, self.tools_page,
                 self.files_page, self.apps_page, self.automation_page,
                 self.about_page]
        for page in pages:
            if page is not None:
                self.stack.addWidget(page)
        outer.addWidget(self.stack, 1)
        self.show_page(0)

    # --------------------------------------------------------------- rail
    def _build_rail(self) -> QWidget:
        rail = QFrame()
        rail.setObjectName("Sidebar")
        rail.setFixedWidth(232)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(10, 14, 10, 14)
        layout.setSpacing(6)

        logo = QLabel()
        logo.setObjectName("SidebarLogo")
        logo.setFixedSize(44, 44)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(icons.logo_pixmap(44))
        layout.addWidget(logo, 0, Qt.AlignHCenter)

        self.state_dot = QLabel()
        self.state_dot.setFixedSize(44, 16)
        self.state_dot.setAlignment(Qt.AlignCenter)
        self._paint_state("idle")
        layout.addWidget(self.state_dot, 0, Qt.AlignHCenter)
        layout.addSpacing(8)

        self._rail_buttons = []
        entries = [("لوحة التحكم", icons.grid_icon(28), 0),
                   ("الشات", icons.chat_icon(28), 1),
                   ("التحكم بالصوت", icons.mic_icon(28), 1),
                   ("الأدوات", icons.gear_icon(28), 2),
                   ("الملفات", icons.monitor_icon(28), 3),
                   ("البرامج", icons.monitor_icon(28), 4),
                   ("الأتمتة", icons.send_icon(28), 5),
                   ("حول", icons.chat_icon(28), 6)]
        for text, icon, index in entries:
            button = QPushButton(text)
            button.setObjectName("RailItem")
            button.setIcon(icon)
            button.setIconSize(QSize(18, 18))
            button.setCheckable(True)
            button.setFixedHeight(40)
            button.setLayoutDirection(Qt.RightToLeft)
            small = button.font()
            small.setPixelSize(11)
            button.setFont(small)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, i=index: self.show_page(i))
            layout.addWidget(button)
            self._rail_buttons.append(button)

        layout.addStretch(1)
        version_card = QFrame()
        version_card.setObjectName("Card")
        version_layout = QVBoxLayout(version_card)
        version_layout.setContentsMargins(10, 8, 10, 8)
        version_layout.setSpacing(2)
        version_name = QLabel(f"Jarvis v{VERSION}")
        version_name.setObjectName("Hint")
        version_line = QLabel("دائماً معاك")
        version_line.setObjectName("Time")
        version_layout.addWidget(version_name)
        version_layout.addWidget(version_line)
        layout.addWidget(version_card)

        settings = QPushButton("الإعدادات")
        settings.setObjectName("RailItem")
        settings.setIcon(icons.gear_icon(28))
        settings.setIconSize(QSize(18, 18))
        settings.setFixedHeight(40)
        settings.setLayoutDirection(Qt.RightToLeft)
        settings.setCursor(Qt.PointingHandCursor)
        settings.clicked.connect(self.open_settings)
        layout.addWidget(settings)
        return rail

    def show_page(self, index: int) -> None:
        if index >= self.stack.count():
            return
        self.stack.setCurrentIndex(index)
        for position, button in enumerate(getattr(self, "_rail_buttons", [])):
            active = position == index
            button.setObjectName("RailItemActive" if active else "RailItem")
            button.setChecked(active)
            button.style().unpolish(button)
            button.style().polish(button)
        if index == 4:
            self._refresh_apps_page()

    def show_chat(self) -> None:
        self.show_page(1)

    # --------------------------------------------------------------- pages
    def _build_chat_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("Root")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        self.chat = ChatArea()
        layout.addWidget(self.chat, 1)
        layout.addWidget(self._build_composer())
        return page

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("Header")
        header.setFixedHeight(66)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 14, 10)
        header_layout.setSpacing(10)

        avatar = QLabel()
        avatar.setObjectName("Avatar")
        avatar.setFixedSize(36, 36)
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setPixmap(icons.logo_pixmap(36))

        titles = QVBoxLayout()
        titles.setSpacing(1)
        self.title_label = QLabel("Jarvis")
        self.title_label.setObjectName("Title")
        self.status_label = QLabel("جاهز")
        self.status_label.setObjectName("Status")
        titles.addWidget(self.title_label)
        titles.addWidget(self.status_label)

        self.model_chip = QLabel("—")
        self.model_chip.setObjectName("Chip")
        self.version_chip = QLabel(f"v{VERSION}")
        self.version_chip.setObjectName("ChipAccent")
        self.version_chip.setToolTip("نسخة البرنامج")

        header_layout.addWidget(avatar)
        header_layout.addLayout(titles)
        header_layout.addStretch(1)
        header_layout.addWidget(self.model_chip)
        header_layout.addWidget(self.version_chip)
        return header

    def _build_composer(self) -> QWidget:
        composer = QWidget()
        composer.setObjectName("Composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(14, 10, 14, 14)
        composer_layout.setSpacing(8)

        box = QFrame()
        box.setObjectName("ComposerBox")
        box_layout = QHBoxLayout(box)
        box_layout.setContentsMargins(8, 5, 6, 5)
        box_layout.setSpacing(4)

        self.mic_button = QPushButton()
        self.mic_button.setIcon(icons.mic_icon())
        self.mic_button.setObjectName("Icon")
        self.mic_button.setFixedSize(34, 34)
        self.mic_button.setIconSize(QSize(19, 19))
        self.mic_button.setToolTip(
            f"اتكلم ({self.cfg.get('hotkey_talk', 'Ctrl+Alt')} — أو Ctrl+Alt+Space)")
        self.mic_button.clicked.connect(self.start_listening)

        self.screen_button = QPushButton()
        self.screen_button.setIcon(icons.monitor_icon(30))
        self.screen_button.setObjectName("Icon")
        self.screen_button.setFixedSize(34, 34)
        self.screen_button.setIconSize(QSize(19, 19))
        self.screen_button.setToolTip("بص على الشاشة (Ctrl+Alt+S)")
        self.screen_button.clicked.connect(self.ask_screen)

        self.input = QLineEdit()
        self.input.setObjectName("ComposerInput")
        self.input.setPlaceholderText(
            f"اكتب سؤالك… أو دوس {self.cfg.get('hotkey_talk', 'Ctrl+Alt')} واتكلم")
        self.input.returnPressed.connect(self.submit)
        self.input.setLayoutDirection(Qt.RightToLeft)

        self.send_button = QPushButton()
        self.send_button.setIcon(icons.send_icon())
        self.send_button.setObjectName("Primary")
        self.send_button.setFixedSize(38, 38)
        self.send_button.setIconSize(QSize(19, 19))
        self.send_button.setToolTip("ابعت (Enter)")
        self.send_button.clicked.connect(self.submit)

        box_layout.addWidget(self.mic_button)
        box_layout.addWidget(self.screen_button)
        box_layout.addWidget(self.input, 1)
        box_layout.addWidget(self.send_button)
        composer_layout.addWidget(box, 1)
        return composer

    def _simple_page(self, title: str) -> tuple:
        page = QWidget()
        page.setObjectName("Root")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("DialogTitle")
        layout.addWidget(heading)
        return page, layout

    def _build_tools_page(self) -> QWidget:
        page, layout = self._simple_page("الأدوات")
        hint = QLabel("كل اللي جارفيس يعمله على الجهاز وفي النت. اطلبه بالكلام عادي.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        viewer = QTextBrowser()
        try:
            import integrations
            viewer.setPlainText(integrations.catalogue())
        except Exception as exc:
            viewer.setPlainText(str(exc))
        viewer.setLayoutDirection(Qt.LeftToRight)
        layout.addWidget(viewer, 1)
        return page

    def _build_files_page(self) -> QWidget:
        page, layout = self._simple_page("الملفات")
        hint = QLabel("فولدراتك السريعة، ومكان إعدادات جارفيس.")
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        row = QHBoxLayout()
        for name in ("Desktop", "Documents", "Downloads"):
            button = QPushButton(name)
            button.clicked.connect(lambda _=False, n=name: self._open_folder(Path.home() / n))
            row.addWidget(button)
        data_button = QPushButton("فولدر جارفيس")
        data_button.clicked.connect(lambda: self._open_folder(config.data_dir()))
        row.addWidget(data_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.recent_files = QTextBrowser()
        self.recent_files.setPlainText("دوس على أي فولدر فوق، أو قوللي «افتح ملف …».")
        layout.addWidget(self.recent_files, 1)
        return page

    def _build_apps_page(self) -> QWidget:
        page, layout = self._simple_page("البرامج المفتوحة")
        self.apps_label = QLabel("…")
        self.apps_label.setObjectName("Hint")
        self.apps_label.setWordWrap(True)
        layout.addWidget(self.apps_label)
        refresh = QPushButton("تحديث")
        refresh.clicked.connect(self._refresh_apps_page)
        layout.addWidget(refresh, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _refresh_apps_page(self) -> None:
        try:
            import assistant
            self.apps_label.setText(assistant.open_apps(12))
        except Exception as exc:
            self.apps_label.setText(f"مش قادر أشوف البرامج: {exc}")

    def _build_automation_page(self) -> QWidget:
        page, layout = self._simple_page("الأتمتة")
        hint = QLabel("هنا هيبقى فيه إجراءات متسلسلة تتسجل مرة وتشتغل بضغطة: "
                      "افتح VS Code، شغّل المشروع، جهّز بيئة الشغل. لسه بتتبني.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        ask = QPushButton("قوللي الخطوات اللي عايزها دلوقتي")
        ask.clicked.connect(lambda: (self.show_chat(), self.input.setFocus()))
        layout.addWidget(ask, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _build_about_page(self) -> QWidget:
        page, layout = self._simple_page("حول")
        text = (f"Jarvis {VERSION}\n"
                f"مساعد شخصي على اللابتوب، من CodePrint.\n\n"
                f"ملفاتك: {config.data_dir()}\n"
                f"الإعدادات: {config.config_path()}\n"
                f"اللوج: {config.log_path()}")
        body = QLabel(text)
        body.setObjectName("Hint")
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(body)
        release = QPushButton("صفحة الإصدارات")
        release.clicked.connect(
            lambda: self._open_folder(None, url="https://github.com/codeprintomar/jarvis-desktop/releases"))
        layout.addWidget(release, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _open_folder(self, path, url: str = "") -> None:
        try:
            if url:
                import webbrowser
                webbrowser.open(url)
            elif path is not None:
                os.startfile(str(path))
        except Exception as exc:
            log(f"open folder failed: {exc}")

    def _paint_state(self, state: str) -> None:
        colors = {"idle": theme.ACCENT, "listening": theme.OK, "thinking": "#f5c451",
                  "speaking": theme.ACCENT_2, "error": theme.DANGER}
        dot = colors.get(state, theme.ACCENT)
        pixmap = QPixmap(44, 16)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(dot))
        painter.drawEllipse(17, 4, 10, 10)
        painter.end()
        if getattr(self, "state_dot", None) is not None:
            self.state_dot.setPixmap(pixmap)

    def _place_window(self) -> None:
        x, y = self.cfg.get("window_x"), self.cfg.get("window_y")
        if isinstance(x, int) and isinstance(y, int):
            self.move(x, y)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = app_icon()
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip("Jarvis — مساعدك على اللابتوب")
        menu = QMenu()
        show_action = QAction("افتح جارفيس", self)
        show_action.triggered.connect(self.show_window)
        talk_action = QAction("اتكلم معايا", self)
        talk_action.triggered.connect(self.start_listening)
        screen_action = QAction("بص على الشاشة", self)
        screen_action.triggered.connect(self.ask_screen)
        settings_action = QAction("الإعدادات", self)
        settings_action.triggered.connect(self.open_settings)
        self.orb_action = QAction("الدائرة العائمة", self)
        self.orb_action.setCheckable(True)
        self.orb_action.setChecked(bool(self.cfg.get("orb_visible")))
        self.orb_action.toggled.connect(lambda checked: self.toggle_orb(checked))
        quit_action = QAction("خروج", self)
        quit_action.triggered.connect(self.quit_app)
        for action in (show_action, talk_action, screen_action, settings_action):
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction(self.orb_action)
        menu.addAction(quit_action)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(
            lambda reason: self.show_window() if reason == QSystemTrayIcon.Trigger else None)
        self._tray.show()

    def _setup_hotkeys(self) -> None:
        try:
            from pynput import keyboard
        except ImportError:
            log("pynput missing: hotkeys off")
            return
        combos = {"<ctrl>+<alt>+space": self.hotkey_toggle.emit,
                  "<ctrl>+<alt>+s": self.hotkey_screen.emit,
                  "<ctrl>+<alt>+j": self.hotkey_toggle.emit}
        try:
            self._hotkey_listener = keyboard.GlobalHotKeys(combos)
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception as exc:
            log(f"hotkeys failed: {exc}")
        # Hold Ctrl+Alt together to talk; letting go sends. Ctrl+Alt+Space still
        # opens the window, for keyboards that swallow a modifier-only combo.
        if self.cfg.get("ptt_enabled", True):
            self._ptt = PushToTalk(self.ptt_start, self.ptt_stop)
            if not self._ptt.start():
                self._ptt = None

    # -------------------------------------------------------------------- orb
    def _start_watch(self) -> None:
        if self.headless or self._watch is not None:
            return
        try:
            import assistant
            self._watch = assistant.ReminderWatch(self.cfg, self._notify)
            self._watch.start()
        except Exception as exc:
            log(f"reminder watch failed: {exc}")

    def _notify(self, text: str) -> None:
        """A tray balloon plus a line in the chat, for things worth interrupting."""
        if self._tray is not None:
            try:
                self._tray.showMessage("Jarvis", text, QSystemTrayIcon.Information, 9000)
            except Exception:
                pass
        self.add_message(text, "tool")

    def _maybe_briefing(self) -> None:
        if self.headless or not self.cfg.get("briefing_on_start"):
            return
        today = datetime.date.today().isoformat()
        if self.cfg.get("last_briefing") == today:
            return
        if not (self.cfg.get("calendar_ics") or self.cfg.get("todoery_key")):
            return
        self.cfg.set("last_briefing", today)
        self.cfg.save()

        def work() -> None:
            try:
                import assistant
                text = assistant.morning_briefing(self.cfg)
            except Exception as exc:
                text = f"مقدرتش أعمل الملخص: {exc}"
            self.briefing_ready.emit(text)

        self.briefing_ready.connect(self._show_briefing)
        threading.Thread(target=work, daemon=True).start()

    def _show_briefing(self, text: str) -> None:
        self.add_message("صباح الخير 👋\n" + text, "bot")
        if self.cfg.get("voice_reply"):
            self.speaker.say("صباح الخير. " + text, enabled=True)

    def _start_telegram(self) -> None:
        token = (self.cfg.get("telegram_token") or "").strip()
        if not token or not self.cfg.get("telegram_enabled") or self.headless:
            return
        try:
            from telegram_bridge import TelegramBridge
            if getattr(self, "telegram", None) is not None:
                self.telegram.stop()
            self.telegram = TelegramBridge(self.cfg, self._answer_telegram,
                                           self.ask_owner_chat)
            self.telegram.start()
        except Exception as exc:
            log(f"telegram bridge failed: {exc}")

    def _mark_attempt(self, chat_id: str, status: str) -> None:
        items = [item for item in (self.cfg.get("telegram_pending") or [])
                 if isinstance(item, dict)]
        for item in items:
            if str(item.get("chat_id")) == str(chat_id):
                item["status"] = status
                break
        self.cfg.set("telegram_pending", items)
        self.cfg.save()

    def approve_telegram(self, chat_id: str) -> None:
        """The owner said yes: bind the chat, even if it was refused before."""
        bridge = getattr(self, "telegram", None)
        if bridge is not None:
            bridge.approve(chat_id)
        else:
            self.cfg.set("telegram_chat_id", str(chat_id))
            blocked = [c for c in (self.cfg.get("telegram_blocked") or [])
                       if str(c) != str(chat_id)]
            self.cfg.set("telegram_blocked", blocked)
            self._mark_attempt(chat_id, "approved")
        self.add_message(f"وافقت على شات تليجرام {chat_id}.", "tool")
        self._start_telegram()

    def reject_telegram(self, chat_id: str) -> None:
        bridge = getattr(self, "telegram", None)
        if bridge is not None:
            bridge.reject(chat_id)
        else:
            blocked = set(str(c) for c in (self.cfg.get("telegram_blocked") or []))
            blocked.add(str(chat_id))
            self.cfg.set("telegram_blocked", sorted(blocked))
            self._mark_attempt(chat_id, "blocked")
        self.add_message(f"رفضت شات تليجرام {chat_id}.", "tool")
        self._start_telegram()

    def ask_owner_chat(self, chat_id: str, label: str) -> bool:
        """Ask inside the window whether this Telegram chat is really his."""
        if self.headless:
            return False
        holder = {"ok": False}
        event = threading.Event()

        def show() -> None:
            self.show_window()
            self.raise_()
            self.activateWindow()
            QApplication.alert(self, 0)          # flash the taskbar button
            dialog = PairDialog(chat_id, label, self)
            dialog.raise_()
            dialog.activateWindow()
            holder["ok"] = dialog.exec_() == QDialog.Accepted
            event.set()

        QTimer.singleShot(0, show)
        event.wait(180)
        if holder["ok"]:
            self.add_message(f"ربطت شات تليجرام {chat_id} ({label}).", "tool")
        else:
            self.add_message(f"رفضت شات تليجرام {chat_id} ({label}).", "tool")
        return holder["ok"]

    def _answer_telegram(self, text: str) -> str:
        try:
            result = self.brain.ask(text, origin="telegram")
            return (result.get("text") or "").strip() or "(مفيش رد)"
        except BrainError as exc:
            return str(exc)
        except Exception as exc:
            return f"حصلت مشكلة: {exc}"

    def _setup_orb(self) -> None:
        # No parent: a child of the window is hidden whenever the window hides.
        self.orb = StatusOrb(self.cfg, None)
        self.orb.clicked.connect(self.show_window)
        self.orb.talk_requested.connect(self.start_listening)
        self.orb.screen_requested.connect(self.ask_screen)
        self.orb.settings_requested.connect(self.open_settings)
        self.orb.quit_requested.connect(self.quit_app)
        self.orb.show()
        self.orb.raise_()
        # Qt.Tool windows can be dropped by the window manager; check now and then
        # so the circle never quietly disappears on him.
        self._orb_guard = QTimer(self)
        self._orb_guard.timeout.connect(self._ensure_orb)
        self._orb_guard.start(5000)

    def _ensure_orb(self) -> None:
        if self.orb is None or self._orb_hidden_session:
            return
        if not self.orb.isVisible():
            self.orb.show()
            self.orb.raise_()

    def set_state(self, state: str) -> None:
        self._paint_state(state)
        if self.orb is not None:
            self.orb.set_state(state)
            if not self.orb.isVisible() and not self._orb_hidden_session:
                self.orb.show()
        if self._tray is not None:
            self._tray.setToolTip("Jarvis — " + STATE_LABELS.get(state, state))

    def toggle_orb(self, visible: bool, persist: bool = False) -> None:
        """Show or hide the circle.

        From the tray menu this is a "not now" for this session only, so it comes
        back on the next start. From the settings window it is remembered.
        """
        self._orb_hidden_session = not visible
        if persist:
            self.cfg.set("orb_visible", bool(visible))
            self.cfg.save()
        if self.orb is not None:
            self.orb.setVisible(bool(visible))
            if visible:
                self.orb.raise_()

    # ------------------------------------------------------------------- chat
    def _tell_orb(self, text: str) -> None:
        if getattr(self, "orb", None) is not None:
            self.orb.set_last_message(text)

    # ---------- the link to the server: status, phone commands, one chat ----------
    def _start_bridge(self) -> None:
        try:
            import bridge as bridge_module
            from config import log
            self.bridge = bridge_module.Bridge(
                self.cfg, run_tool=self._bridge_tool, on_turn=self._bridge_turn, log=log)
            self.bridge.start()
        except Exception as exc:
            from config import log
            log(f"bridge start failed: {exc}")
            self.bridge = None

    def _bridge_tool(self, name: str, args: dict):
        """A command that came from the phone runs with the normal tools."""
        import tools as toolmod
        return toolmod.run_action(name, args or {}, confirm_cb=None, origin="local", allow_mutations=True)

    def _bridge_turn(self, role: str, text: str) -> None:
        """Called from the bridge thread: hop to the GUI thread before touching widgets."""
        self.bridge_turn.emit(role, text)

    def _on_bridge_turn(self, role: str, text: str) -> None:
        """A line said on the phone or Telegram, shown here as if it was said here."""
        self._from_bridge = True
        try:
            self.add_message(text, "user" if role == "user" else "bot")
        finally:
            self._from_bridge = False

    def add_message(self, text: str, kind: str = "bot") -> None:
        self.chat.add(text, kind)
        if kind in ("user", "bot") and (text or "").strip():
            self._tell_orb(text)
            bridge = getattr(self, "bridge", None)
            if bridge is not None and not getattr(self, "_from_bridge", False):
                bridge.push_turn("user" if kind == "user" else "assistant", text)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_busy(self, busy: bool) -> None:
        """Kept for callers that only know "something is running"."""
        self._refresh_busy()

    def _ready_text(self) -> str:
        try:
            provider = self.brain.provider().name
        except BrainError:
            # Say what to do, not just what is missing.
            if getattr(self, "model_chip", None) is not None:
                self.model_chip.setText("محتاج مفتاح ⚙")
            return "محتاج مفتاح — افتح الإعدادات ⚙ والصق مفتاح Groq أو Gemini"
        if getattr(self, "model_chip", None) is not None:
            self.model_chip.setText(provider)
        return f"جاهز • {provider}"

    def show_welcome(self) -> None:
        self.add_message(
            "أهلاً يا عمر 👋\n"
            "أنا جارفيس، مساعدك على اللابتوب. قبل ما نبدأ محتاج مفتاح مجاني واحد "
            "(Gemini أو Groq) — من غير كارت بنك.\n"
            "افتح الإعدادات ⚙ وحط المفتاح، وبعدها أقدر أجاوب على أي سؤال، "
            "أبص على الشاشة، أقرأ ملفاتك، وأفتح البرامج.", "bot")
        self.set_status("محتاج مفتاح من الإعدادات")
        self.open_settings()

    def submit(self, text: str = "", screen: bool = False) -> None:
        """Send a question. Several can run at once: the window never waits."""
        question = (text or self.input.text()).strip()
        if not question and not screen:
            return
        if len(self._asks) >= MAX_PARALLEL_ASKS:
            self.set_status(f"فيه {len(self._asks)} طلبات شغالة — استنى واحد يخلص")
            return
        if screen and not question:
            question = "بص على الشاشة وقوللي فيها إيه، ولو فيه حاجة مهمة نبهني."
        self.input.clear()
        self.add_message(question, "user")
        self._ask_seq += 1
        ask_id = f"ask{self._ask_seq}"
        # The answer bubble is created right here, under its own question, so
        # three answers arriving in a different order still sit in the right
        # place and never look like they belong to someone else's question.
        bubble = self.chat.add("بيفكر…", "bot")
        self._asks[ask_id] = {"bubble": bubble, "text": "",
                              "question": question, "worker": None}
        worker = AskWorker(self.brain, question, screen, ask_id=ask_id)
        worker.delta.connect(self.on_delta)
        worker.done.connect(self.on_answer)
        worker.status.connect(self.on_ask_status)
        self._asks[ask_id]["worker"] = worker
        worker.start()
        self._arm_watchdog(ask_id)
        self._refresh_busy()
        self.set_state("thinking")

    # ------------------------------------------------------------- watchdogs
    def _arm_watchdog(self, ask_id: str) -> None:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._ask_timed_out(ask_id))
        timer.start(ASK_TIMEOUT_MS)
        self._watchdogs[ask_id] = timer

    def _stop_watchdog(self, ask_id: str) -> None:
        timer = self._watchdogs.pop(ask_id, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _ask_timed_out(self, ask_id: str) -> None:
        ask = self._asks.pop(ask_id, None)
        if ask is None:
            return
        self._watchdogs.pop(ask_id, None)
        worker = ask.get("worker")
        if worker is not None:
            for signal, slot in ((worker.done, self.on_answer),
                                 (worker.delta, self.on_delta),
                                 (worker.status, self.on_ask_status)):
                try:
                    signal.disconnect(slot)
                except Exception:
                    pass
        text = ("الطلب ده خد وقت أطول من المعتاد فسِبتُه. جرّب تاني، ولو بيكرر "
                "قوللي عايز تعمل إيه بالظبط وأنا أعملها على طول.")
        if ask.get("bubble") is not None:
            ask["bubble"].set_text(text)
        else:
            self.add_message(text, "bot")
        self._refresh_busy()

    # ---------------------------------------------------------------- events
    def _refresh_busy(self) -> None:
        running = len(self._asks)
        self._busy = running > 0
        # The composer stays usable on purpose: he can ask something else while
        # a search or a tool is still running.
        self.send_button.setEnabled(True)
        self.screen_button.setEnabled(True)
        self.mic_button.setEnabled(self._listen_worker is None)
        if running:
            self.set_status(f"بشتغل على {running} طلب في نفس الوقت…"
                            if running > 1 else "بيفكر…")
        else:
            self.set_status(self._ready_text())
            self.set_state("idle")

    def on_ask_status(self, ask_id: str, text: str) -> None:
        ask = self._asks.get(ask_id)
        if ask is None:
            return
        # Before the first real word, the bubble says what it is doing right now
        # ("بنفّذ open_app…"), so a slow tool still looks alive.
        if not ask["text"].strip() and (text or "").strip() and ask.get("bubble") is not None:
            ask["bubble"].set_text(text)
        if len(self._asks) <= 1:
            self.set_status(text)

    def on_delta(self, ask_id: str, chunk: str) -> None:
        ask = self._asks.get(ask_id)
        if ask is None or not chunk:
            return
        ask["text"] += chunk
        if ask["text"].strip() and ask.get("bubble") is not None:
            ask["bubble"].set_text(ask["text"])
        self._tell_orb(ask["text"])
        self.chat.scroll_bottom()
        self.set_state("speaking")

    def on_answer(self, ask_id: str, result: dict) -> None:
        self._stop_watchdog(ask_id)
        ask = self._asks.pop(ask_id, None)
        if ask is None:
            return
        text = (result.get("text") or "").strip()
        if not text:
            text = "الموديل رجع رد فاضي. جرب تاني — ولو بتتكرر ابعتلي jarvis.log."
        if ask.get("bubble") is not None:
            ask["bubble"].set_text(text)
        else:
            self.add_message(text, "bot")
        if self.cfg.get("voice_reply") and not result.get("error") and not self._asks:
            import speech as speech_module
            headline = speech_module.short_version(text)
            if headline:
                self.speaker.say(headline, enabled=True)
        if result.get("error"):
            self.set_state("error")
            QTimer.singleShot(4000, lambda: self.set_state("idle"))
        elif not self._asks:
            self.set_state("speaking")
            QTimer.singleShot(2600, lambda: self.set_state("idle"))
        self._refresh_busy()
        if not self._asks:
            first = result.get("ttft_ms") or 0
            total = result.get("total_ms") or result.get("ms") or 0
            if total:
                self.set_status(f"{self._ready_text()} • أول كلمة "
                                f"{first / 1000:.1f}s • الإجابة {total / 1000:.1f}s")

    # ------------------------------------------------------------------ voice
    def ptt_start(self) -> None:
        """Both keys are held: start recording right away."""
        if self._listen_worker is not None:
            return
        self._ptt_cancelled = False
        self._ptt_stop = threading.Event()
        self.set_status("بسمعك… سيب الزراير لما تخلص")
        self.start_listening(stop_event=self._ptt_stop)

    def ptt_stop(self, cancelled: bool = False) -> None:
        """A key was let go: stop recording and send what was said."""
        self._ptt_cancelled = bool(cancelled)
        if self._ptt_stop is not None:
            self._ptt_stop.set()

    def start_listening(self, stop_event=None) -> None:
        if self._listen_worker is not None:
            return
        self.set_status("بسمعك… اتكلم")
        self.set_state("listening")
        self.mic_button.setEnabled(False)
        self._listen_worker = ListenWorker(self.cfg.get("groq_key", ""), stop_event=stop_event)
        self._listen_worker.heard.connect(self.on_heard)
        self._listen_worker.start()

    def on_heard(self, text: str) -> None:
        self._listen_worker = None
        self._ptt_stop = None
        self.mic_button.setEnabled(True)
        if self._ptt_cancelled:
            self._ptt_cancelled = False
            self.set_status(self._ready_text())
            self.set_state("idle")
            return
        if not text:
            self.set_status("مسمعتش حاجة — جرب تاني")
            self.set_state("error")
            QTimer.singleShot(2000, lambda: self.set_state("idle"))
            return
        self.input.setText(text)
        self.submit()

    def ask_screen(self) -> None:
        self.submit("بص على الشاشة وقوللي فيها إيه.", screen=True)

    # --------------------------------------------------------------- settings
    def open_command_center(self) -> None:
        self.show_page(0)
        self.show_window()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.cfg, self)
        if dialog.exec_() == QDialog.Accepted:
            self.cfg.load()
            self.brain = Brain(self.cfg, confirm_cb=self.ask_confirm, on_status=self.set_status)
            try:
                import tools as toolmod
                toolmod.set_autostart(bool(self.cfg.get("autostart")))
            except Exception as exc:
                log(f"autostart failed: {exc}")
            self.set_status(self._ready_text())
            self.toggle_orb(bool(self.cfg.get("orb_visible")), persist=True)
            self._start_telegram()
            if getattr(self, "orb_action", None) is not None:
                self.orb_action.setChecked(bool(self.cfg.get("orb_visible")))
            self.add_message("تمام، الإعدادات اتحفظت.", "tool")

    def ask_confirm(self, reason: str, command: str) -> bool:
        """Block the worker thread until the owner answers in the window.

        The dialog itself is opened by the window thread through a signal: a
        worker thread has no event loop, so a timer started there never fires.
        """
        if self.headless:
            return False
        holder = {"ok": False}
        event = threading.Event()
        self.confirm_requested.emit(reason, command, (event, holder))
        event.wait(120)
        return holder["ok"]

    def show_confirm(self, reason: str, command: str, box) -> None:
        event, holder = box
        self.show_window()
        try:
            dialog = ConfirmDialog(reason, command, self)
            holder["ok"] = dialog.exec_() == QDialog.Accepted
        except Exception as exc:
            log(f"confirm dialog failed: {exc}")
            holder["ok"] = False
        finally:
            event.set()

    # ------------------------------------------------------------ window glue
    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def on_hotkey_toggle(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_window()
            self.input.setFocus()

    def on_hotkey_screen(self) -> None:
        self.show_window()
        self.ask_screen()

    def quit_app(self) -> None:
        if self._ptt is not None:
            self._ptt.stop()
        if self.orb is not None:
            self.cfg.set("orb_x", self.orb.x())
            self.cfg.set("orb_y", self.orb.y())
            self.orb.hide()
        self.cfg.set("window_x", self.x())
        self.cfg.set("window_y", self.y())
        self.cfg.save()
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
        QApplication.quit()

    def changeEvent(self, event) -> None:     # minimising must not take the circle
        if event.type() == QEvent.WindowStateChange:
            self._ensure_orb()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:      # closing hides to the tray
        self._ensure_orb()
        self.cfg.set("window_x", self.x())
        self.cfg.set("window_y", self.y())
        self.cfg.save()
        if self._tray is not None and self.cfg.get("close_to_tray"):
            event.ignore()
            self.hide()
            self.set_state("idle")
            self._tray.showMessage("Jarvis", "لسه شغال في التراي. اضغط Ctrl+Alt+Space.",
                                   QSystemTrayIcon.Information, 2500)
        else:
            event.accept()


# ----------------------------------------------------------------------- icon

def app_icon() -> QIcon:
    icon_path = base_dir() / "assets" / "icon.ico"
    if icon_path.exists():
        return QIcon(str(icon_path))
    return icons.logo_icon()


# --------------------------------------------------------------------- probes

def render_screens(outdir: str) -> int:
    """Used by --selftest: draw every screen to a PNG so the build can prove it."""
    target = Path(outdir)
    target.mkdir(parents=True, exist_ok=True)
    cfg = Config()
    window = MainWindow(cfg, headless=True)
    window.show_page(1)                    # the chat is the first screenshot
    window.chat.clear_all()
    window.add_message("عايز أعرف إيه اللي على الشاشة دلوقتي", "user")
    window.add_message("على الشاشة برنامج VS Code مفتوح على ملف main.py، وفيه 3 أخطاء "
                       "في التيرمنال تحت. تحب أقرأهملك؟", "bot")
    window.add_message("اقرأ الملف اللي على الديسكتوب واسمه تقرير.pdf", "user")
    window.add_message("الملف 12 صفحة، أهم حاجة فيه إن مبيعات ديسمبر زادت 18% عن نوفمبر.",
                       "bot")
    window.set_status("جاهز • Gemini")
    window.show()
    QApplication.processEvents()
    time.sleep(0.2)
    QApplication.processEvents()
    window.grab().save(str(target / "01-main-ar.png"))

    window.chat.clear_all()
    window.add_message("open chrome and tell me what's on screen", "user")
    window.add_message("Chrome is open on the CodePrint dashboard. Nothing looks broken.",
                       "bot")
    QApplication.processEvents()
    window.grab().save(str(target / "02-main-en.png"))

    settings = SettingsDialog(cfg)
    settings.resize(500, 820)
    settings.show()
    QApplication.processEvents()
    settings.grab().save(str(target / "03-settings.png"))
    settings.close()

    confirm = ConfirmDialog("حذف ملفات أو فولدرات",
                            "del /s C:\\Users\\omar\\Desktop\\*")
    confirm.show()
    QApplication.processEvents()
    confirm.grab().save(str(target / "04-safety.png"))
    confirm.close()

    # the floating circle, in every state it can show
    from orb import StatusOrb
    states = ["idle", "listening", "thinking", "speaking", "error"]
    cell = 140
    canvas = QPixmap(cell * len(states), cell)
    canvas.fill(QColor(theme.BG))
    painter = QPainter(canvas)
    for index, state in enumerate(states):
        orb = StatusOrb(cfg)
        orb.set_state(state)
        shot = QPixmap(orb.size())
        shot.fill(Qt.transparent)
        orb.render(shot)
        painter.drawPixmap(index * cell + (cell - orb.width()) // 2,
                           (cell - orb.height()) // 2, shot)
        orb.hide()
    painter.end()
    canvas.save(str(target / "06-orb-states.png"))

    # the hover card that appears beside the circle
    from orb import MessageCard
    card = MessageCard()
    sample = ("تمام يا عمر — الملف 12 صفحة، وفيه إن مبيعات ديسمبر زادت 18% عن نوفمبر. "
              "أهم ٣ نقاط: أول حاجة كذا، وتاني حاجة كذا، وتالت حاجة كذا. "
              "لو عايز التفاصيل الكاملة دوس على الرسالة في الشات.")
    card.set_message(sample, theme.ACCENT)
    card.place_beside(QRect(560, 300, 96, 96), QRect(500, 0, 1200, 800))
    hover_orb = StatusOrb(cfg)
    hover_orb.set_state("idle")
    orb_shot = QPixmap(hover_orb.size())
    orb_shot.fill(Qt.transparent)
    hover_orb.render(orb_shot)
    hover_orb.hide()
    margin = 20
    wide = QPixmap(card.width() + hover_orb.width() + margin * 3,
                   max(card.height(), hover_orb.height()) + margin * 2)
    wide.fill(QColor(theme.BG))
    wide_painter = QPainter(wide)
    wide_painter.drawPixmap(margin,
                            (wide.height() - hover_orb.height()) // 2, orb_shot)
    card.render(wide_painter, QPoint(margin + hover_orb.width() + 6,
                                     (wide.height() - card.height()) // 2))
    wide_painter.end()
    wide.save(str(target / "07-orb-card.png"))

    # the dashboard page, inside the real window
    window.show_page(0)
    window.dashboard_page.refresh()
    QApplication.processEvents()
    window.dashboard_page.grab().save(str(target / "08-command-center.png"))
    window.show_page(1)

    window.close()
    return 0


def run_demo() -> int:
    """--demo: a live window with a sample conversation, for the desktop shot."""
    cfg = Config()
    window = MainWindow(cfg, headless=False, welcome=False)
    window.chat.clear_all()
    window.add_message("افتح كروم", "user")
    window.add_message("فتحت chrome.", "bot")
    window.add_message("بص على الشاشة وقوللي فيها إيه", "user")
    window.add_message("على الشاشة جوجل مفتوح على صفحة البحث، وفيه 6 تابات. "
                       "التاب النشط فيه نتايج بحث عن Python.", "bot")
    window.show_window()
    return 0
