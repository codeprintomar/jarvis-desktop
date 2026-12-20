"""The window: one chat, one microphone, one screen button.

Nothing here talks to a model directly. The heavy work runs on a worker thread
so the window never freezes while an answer is on its way.
"""
from __future__ import annotations

import datetime
import os
import sys
import threading
import time
from pathlib import Path

from PyQt5.QtCore import (QEvent, QPoint, QSize, Qt, QThread, QTimer, QUrl,
                          pyqtSignal)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QComboBox, QDialog,
                             QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                             QMessageBox, QPushButton, QScrollArea, QSizePolicy,
                             QSystemTrayIcon, QVBoxLayout, QWidget)

import icons
import theme
from orb import STATE_LABELS, StatusOrb
from brain import Brain, BrainError
from config import APP_NAME, VERSION, Config, base_dir, log
from voice import Speaker, has_arabic, listen


# --------------------------------------------------------------------- worker

class AskWorker(QThread):
    done = pyqtSignal(dict)
    status = pyqtSignal(str)
    delta = pyqtSignal(str)

    def __init__(self, brain: Brain, text: str, screen: bool = False) -> None:
        super().__init__()
        self.brain = brain
        self.text = text
        self.screen = screen

    def run(self) -> None:
        try:
            result = self.brain.ask(self.text, screen_hint=self.screen,
                                    on_delta=self.delta.emit)
        except BrainError as exc:
            result = {"text": str(exc), "images": [], "ms": 0, "error": True}
        except Exception as exc:                       # never lose the window
            import traceback
            log("ask failed: " + traceback.format_exc())
            result = {"text": f"حصلت مشكلة: {exc}", "images": [], "ms": 0, "error": True}
        self.done.emit(result)


class ListenWorker(QThread):
    heard = pyqtSignal(str)

    def __init__(self, groq_key: str) -> None:
        super().__init__()
        self.groq_key = groq_key

    def run(self) -> None:
        try:
            text = listen(self.groq_key)
        except Exception as exc:
            log(f"listen failed: {exc}")
            text = ""
        self.heard.emit(text)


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
    def __init__(self, text: str, kind: str = "bot", parent=None) -> None:
        super().__init__(parent)
        rtl = has_arabic(text)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setLayoutDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        label.setAlignment((Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignVCenter)
        label.setObjectName({"user": "BubbleUser", "tool": "BubbleTool"}.get(kind, "BubbleBot"))
        probe = QFont(theme.FONT)
        probe.setPixelSize(14)
        metrics = QFontMetrics(probe)
        width = metrics.boundingRect(0, 0, 340, 10000, Qt.TextWordWrap, text).width()
        label.setFixedWidth(max(90, min(380, width + 30)))
        self._label = label
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum)


class ChatArea(QScrollArea):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Chat")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._body.setObjectName("ChatBody")
        self._layout = QVBoxLayout(self._body)
        self._layout.setContentsMargins(14, 14, 14, 14)
        self._layout.setSpacing(9)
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
        self.setMinimumWidth(440)
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("شات تليجرام بيحاول يكلم جارفيس")
        title.setStyleSheet("font-size:16px; font-weight:700;")
        layout.addWidget(title)

        body = QLabel(f"الاسم: {label}\nالشات: {chat_id}\n\nلو ده انت، وافق وهيبقى ده "
                      "الشات الوحيد المسموح. لو مش انت، ارفضه وخلاص.")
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


class SettingsDialog(QDialog):
    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("إعدادات Jarvis")
        self.setMinimumWidth(480)
        self.setStyleSheet(theme.QSS)
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(500, 640)
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        header = QLabel("الإعدادات")
        header.setStyleSheet("font-size:17px; font-weight:700;")
        layout.addWidget(header)

        intro = QLabel("المفاتيح دي مجانية ومحتاجة إيميل بس، من غير أي كارت بنك. "
                       "حط مفتاح واحد على الأقل.")
        intro.setWordWrap(True)
        intro.setObjectName("Hint")
        layout.addWidget(intro)

        layout.addWidget(self._section("Google Gemini (مجاني — بيشوف الصور)"))
        self.gemini = QLineEdit(cfg.get("gemini_key"))
        self.gemini.setEchoMode(QLineEdit.Password)
        self.gemini.setPlaceholderText("AIza…")
        layout.addWidget(self.gemini)
        gemini_row = QHBoxLayout()
        gemini_link = QPushButton("افتح صفحة المفتاح")
        gemini_link.clicked.connect(lambda: self._open("https://aistudio.google.com/app/apikey"))
        gemini_row.addWidget(gemini_link)
        gemini_row.addStretch(1)
        layout.addLayout(gemini_row)

        layout.addWidget(self._section("Groq (مجاني — أسرع، وبيسمع الصوت)"))
        self.groq = QLineEdit(cfg.get("groq_key"))
        self.groq.setEchoMode(QLineEdit.Password)
        self.groq.setPlaceholderText("gsk_…")
        layout.addWidget(self.groq)
        groq_row = QHBoxLayout()
        groq_link = QPushButton("افتح صفحة المفتاح")
        groq_link.clicked.connect(lambda: self._open("https://console.groq.com/keys"))
        groq_row.addWidget(groq_link)
        groq_row.addStretch(1)
        layout.addLayout(groq_row)

        layout.addWidget(self._section("الموديل"))
        self.provider = QComboBox()
        self.provider.addItem("تلقائي (الأفضل المتاح)", "auto")
        self.provider.addItem("Gemini", "gemini")
        self.provider.addItem("Groq", "groq")
        index = self.provider.findData(cfg.get("provider", "auto"))
        self.provider.setCurrentIndex(max(0, index))
        layout.addWidget(self.provider)

        layout.addWidget(self._section("الموديلات (لو جوجل غيّرت الأسماء)"))
        gemini_model_label = QLabel("موديل Gemini")
        gemini_model_label.setObjectName("Hint")
        layout.addWidget(gemini_model_label)
        self.gemini_model = QLineEdit(cfg.get("gemini_model"))
        self.gemini_model.setLayoutDirection(Qt.LeftToRight)
        self.gemini_model.setPlaceholderText("gemini-3.5-flash-lite")
        layout.addWidget(self.gemini_model)
        groq_model_label = QLabel("موديل Groq")
        groq_model_label.setObjectName("Hint")
        layout.addWidget(groq_model_label)
        self.groq_model = QLineEdit(cfg.get("groq_text_model"))
        self.groq_model.setLayoutDirection(Qt.LeftToRight)
        self.groq_model.setPlaceholderText("llama-3.3-70b-versatile")
        layout.addWidget(self.groq_model)
        model_hint = QLabel("الافتراضي gemini-3.5-flash-lite: مجاني 500 طلب في اليوم، وسريع. "
                            "الموديلات الأكبر بطيئة في الرد الصوتي.")
        model_hint.setWordWrap(True)
        model_hint.setObjectName("Hint")
        layout.addWidget(model_hint)

        layout.addWidget(self._section("الصوت (ElevenLabs)"))
        eleven_label = QLabel("مفتاح ElevenLabs + الـVoice ID. لو فاضي هيستخدم صوت الجهاز.")
        eleven_label.setObjectName("Hint")
        eleven_label.setWordWrap(True)
        layout.addWidget(eleven_label)
        self.eleven_key = QLineEdit(cfg.get("eleven_key"))
        self.eleven_key.setEchoMode(QLineEdit.Password)
        self.eleven_key.setLayoutDirection(Qt.LeftToRight)
        self.eleven_key.setPlaceholderText("xi-api-key")
        layout.addWidget(self.eleven_key)
        self.eleven_voice = QLineEdit(cfg.get("eleven_voice_id"))
        self.eleven_voice.setLayoutDirection(Qt.LeftToRight)
        self.eleven_voice.setPlaceholderText("Voice ID (مثلًا 21m00Tcm4TlvDq8ikWAM)")
        layout.addWidget(self.eleven_voice)
        try:
            import speech as speech_module
            note = speech_module.status_text(cfg)
        except Exception:
            note = ""
        self.speech_note = QLabel(note)
        self.speech_note.setObjectName("Hint")
        self.speech_note.setWordWrap(True)
        layout.addWidget(self.speech_note)

        layout.addWidget(self._section("الميل (قراءة بس)"))
        mail_label = QLabel("عنوان الجيميل + «كلمة مرور التطبيق» من myaccount.google.com/apppasswords")
        mail_label.setObjectName("Hint")
        mail_label.setWordWrap(True)
        layout.addWidget(mail_label)
        self.gmail_address = QLineEdit(cfg.get("gmail_address"))
        self.gmail_address.setLayoutDirection(Qt.LeftToRight)
        self.gmail_address.setPlaceholderText("name@gmail.com")
        layout.addWidget(self.gmail_address)
        self.gmail_password = QLineEdit(cfg.get("gmail_app_password"))
        self.gmail_password.setEchoMode(QLineEdit.Password)
        self.gmail_password.setLayoutDirection(Qt.LeftToRight)
        self.gmail_password.setPlaceholderText("16 حرف من جوجل")
        layout.addWidget(self.gmail_password)

        layout.addWidget(self._section("الربط (اختياري)"))
        todoery_label = QLabel("مفتاح تودوري — من التطبيق: إعدادات ← ربط اللابتوب ← انسخ المفتاح")
        todoery_label.setObjectName("Hint")
        todoery_label.setWordWrap(True)
        layout.addWidget(todoery_label)
        self.todoery = QLineEdit(cfg.get("todoery_key"))
        self.todoery.setLayoutDirection(Qt.LeftToRight)
        self.todoery.setPlaceholderText("مفتاح ربط تودوري")
        layout.addWidget(self.todoery)

        calendar_label = QLabel("لينك كالندر — جوجل كالندر (على الويب) ← إعدادات التقويم ← "
                                "«العنوان السري بصيغة iCal» ← انسخه")
        calendar_label.setObjectName("Hint")
        calendar_label.setWordWrap(True)
        layout.addWidget(calendar_label)
        self.calendar = QLineEdit(cfg.get("calendar_ics"))
        self.calendar.setLayoutDirection(Qt.LeftToRight)
        self.calendar.setPlaceholderText("https://calendar.google.com/calendar/ical/…/basic.ics")
        layout.addWidget(self.calendar)

        telegram_label = QLabel("تليجرام — بوت جديد من @BotFather (/newbot) وابعت التوكن هنا، "
                                "وبعدها ابعت للبوت أول رسالة من موبايلك")
        telegram_label.setObjectName("Hint")
        telegram_label.setWordWrap(True)
        layout.addWidget(telegram_label)
        self.telegram = QLineEdit(cfg.get("telegram_token"))
        self.telegram.setLayoutDirection(Qt.LeftToRight)
        self.telegram.setPlaceholderText("123456789:AA…")
        layout.addWidget(self.telegram)
        chat_id = str(cfg.get("telegram_chat_id") or "").strip()
        chat_row = QHBoxLayout()
        self.chat_label = QLabel("الشات المسموح: " + (chat_id or "لسه مفيش — ابعت للبوت "
                                                      "وبعدها وافق هنا"))
        self.chat_label.setObjectName("Hint")
        self.chat_label.setWordWrap(True)
        revoke = QPushButton("افصل الشات")
        revoke.setEnabled(bool(chat_id))
        revoke.clicked.connect(self._revoke_chat)
        chat_row.addWidget(self.chat_label, 1)
        chat_row.addWidget(revoke)
        layout.addLayout(chat_row)

        layout.addWidget(self._section("السلوك"))
        self.voice_reply = QCheckBox("يرد عليّ بالصوت")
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
        self.confirm = QCheckBox("يسألني قبل أي أمر خطير")
        self.confirm.setChecked(bool(cfg.get("confirm_dangerous")))
        self.confirm.setEnabled(False)
        layout.addWidget(self.voice_reply)
        layout.addWidget(self.autostart)
        layout.addWidget(self.orb_visible)
        layout.addWidget(self.close_to_tray)
        layout.addWidget(self.briefing)
        layout.addWidget(self.reminders)
        layout.addWidget(self.confirm)

        self.test_label = QLabel("")
        self.test_label.setObjectName("Hint")
        self.test_label.setWordWrap(True)
        self.test_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.test_label)

        buttons = QHBoxLayout()
        test_button = QPushButton("اختبر الاتصال")
        test_button.clicked.connect(self._test)
        cancel = QPushButton("إلغاء")
        cancel.clicked.connect(self.reject)
        save = QPushButton("حفظ")
        save.setObjectName("Primary")
        save.clicked.connect(self._save)
        buttons.addWidget(test_button)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)

        form = QWidget()
        form.setLayout(layout)
        form.setStyleSheet("background: transparent;")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 12)
        outer.setSpacing(8)
        outer.addWidget(scroll, 1)
        button_row = QWidget()
        button_row.setLayout(buttons)
        outer.addWidget(button_row)

        self._apply_fields()

    def _section(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("Section")
        return label

    def _apply_fields(self) -> None:
        if getattr(self, "gemini_model", None) is not None:
            self.cfg.set("gemini_model", self.gemini_model.text().strip() or "gemini-3.5-flash-lite")
            self.cfg.set("groq_text_model", self.groq_model.text().strip() or "llama-3.3-70b-versatile")
        if getattr(self, "eleven_key", None) is not None:
            self.cfg.set("eleven_key", self.eleven_key.text().strip())
            self.cfg.set("eleven_voice_id", self.eleven_voice.text().strip())
            self.cfg.set("gmail_address", self.gmail_address.text().strip())
            self.cfg.set("gmail_app_password", self.gmail_password.text().strip())
            self.cfg.set("briefing_on_start", self.briefing.isChecked())
            self.cfg.set("reminders_enabled", self.reminders.isChecked())
        if getattr(self, "todoery", None) is not None:
            self.cfg.set("todoery_key", self.todoery.text().strip())
            self.cfg.set("calendar_ics", self.calendar.text().strip())
            self.cfg.set("telegram_token", self.telegram.text().strip())
        self.cfg.set("gemini_key", self.gemini.text().strip())
        self.cfg.set("groq_key", self.groq.text().strip())
        self.cfg.set("provider", self.provider.currentData())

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

    def __init__(self, cfg: Config, headless: bool = False, welcome: bool = True) -> None:
        super().__init__()
        self.cfg = cfg
        self.headless = headless
        self.brain = Brain(cfg, confirm_cb=self.ask_confirm, on_status=self.set_status)
        self.speaker = Speaker(cfg)
        self._busy = False
        self._worker = None
        self._listen_worker = None
        self._hotkey_listener = None
        self._tray = None
        self._watch = None

        self.setWindowTitle(APP_NAME)
        self.setStyleSheet(theme.QSS)
        self.setMinimumSize(430, 560)
        self.resize(520, 700)
        self._build()
        self._place_window()
        self.orb = None
        if not headless:
            self._setup_tray()
            self._setup_hotkeys()
            self._setup_orb()
            self._start_telegram()
            self._start_watch()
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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        header.setObjectName("Header")
        header.setFixedHeight(64)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 8, 12, 8)
        header_layout.setSpacing(10)

        avatar = QLabel()
        avatar.setObjectName("Avatar")
        avatar.setFixedSize(36, 36)
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setPixmap(icons.logo_pixmap(36))

        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title_label = QLabel("Jarvis")
        self.title_label.setObjectName("Title")
        self.status_label = QLabel("جاهز")
        self.status_label.setObjectName("Status")
        titles.addWidget(self.title_label)
        titles.addWidget(self.status_label)

        settings_button = QPushButton()
        settings_button.setIcon(icons.gear_icon())
        settings_button.setObjectName("Icon")
        settings_button.setFixedWidth(38)
        settings_button.setToolTip("الإعدادات")
        settings_button.clicked.connect(self.open_settings)

        header_layout.addWidget(avatar)
        header_layout.addLayout(titles)
        header_layout.addStretch(1)
        header_layout.addWidget(settings_button)
        outer.addWidget(header)

        self.chat = ChatArea()
        outer.addWidget(self.chat, 1)

        composer = QWidget()
        composer.setObjectName("Composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(12, 10, 12, 12)
        composer_layout.setSpacing(8)

        self.input = QLineEdit()
        self.input.setPlaceholderText("اكتب سؤالك… أو اضغط Ctrl+Alt+Space واتكلم")
        self.input.returnPressed.connect(self.submit)
        self.input.setLayoutDirection(Qt.RightToLeft)

        self.mic_button = QPushButton()
        self.mic_button.setIcon(icons.mic_icon())
        self.mic_button.setObjectName("Icon")
        self.mic_button.setFixedWidth(40)
        self.mic_button.setToolTip("اتكلم (Ctrl+Alt+Space)")
        self.mic_button.clicked.connect(self.start_listening)

        self.screen_button = QPushButton()
        self.screen_button.setIcon(icons.monitor_icon())
        self.screen_button.setObjectName("Icon")
        self.screen_button.setFixedWidth(40)
        self.screen_button.setToolTip("بص على الشاشة (Ctrl+Alt+S)")
        self.screen_button.clicked.connect(self.ask_screen)

        self.send_button = QPushButton()
        self.send_button.setIcon(icons.send_icon())
        self.send_button.setObjectName("Primary")
        self.send_button.setFixedWidth(44)
        self.send_button.clicked.connect(self.submit)

        composer_layout.addWidget(self.mic_button)
        composer_layout.addWidget(self.screen_button)
        composer_layout.addWidget(self.input, 1)
        composer_layout.addWidget(self.send_button)
        outer.addWidget(composer)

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
        self.orb_action.toggled.connect(self.toggle_orb)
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

    def ask_owner_chat(self, chat_id: str, label: str) -> bool:
        """Ask inside the window whether this Telegram chat is really his."""
        if self.headless:
            return False
        holder = {"ok": False}
        event = threading.Event()

        def show() -> None:
            self.show_window()
            dialog = PairDialog(chat_id, label, self)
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
        self.orb = StatusOrb(self.cfg, self)
        self.orb.clicked.connect(self.show_window)
        self.orb.talk_requested.connect(self.start_listening)
        self.orb.screen_requested.connect(self.ask_screen)
        self.orb.settings_requested.connect(self.open_settings)
        self.orb.quit_requested.connect(self.quit_app)
        if self.cfg.get("orb_visible"):
            self.orb.show()

    def set_state(self, state: str) -> None:
        if self.orb is not None:
            self.orb.set_state(state)
            if state != "idle" and not self.orb.isVisible() and self.cfg.get("orb_visible"):
                self.orb.show()
        if self._tray is not None:
            self._tray.setToolTip("Jarvis — " + STATE_LABELS.get(state, state))

    def toggle_orb(self, visible: bool) -> None:
        self.cfg.set("orb_visible", bool(visible))
        self.cfg.save()
        if self.orb is not None:
            self.orb.setVisible(bool(visible))

    # ------------------------------------------------------------------- chat
    def add_message(self, text: str, kind: str = "bot") -> None:
        self.chat.add(text, kind)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.send_button.setEnabled(not busy)
        self.mic_button.setEnabled(not busy)
        self.screen_button.setEnabled(not busy)
        if not busy:
            self.set_status(self._ready_text())

    def _ready_text(self) -> str:
        try:
            provider = self.brain.provider().name
        except BrainError:
            provider = "بدون مفتاح"
        return f"جاهز • {provider} • v{VERSION}"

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
        if self._busy:
            return
        question = (text or self.input.text()).strip()
        if not question and not screen:
            return
        if screen and not question:
            question = "بص على الشاشة وقوللي فيها إيه، ولو فيه حاجة مهمة نبهني."
        self.input.clear()
        self.add_message(question, "user")
        self.set_busy(True)
        self.set_status("بيفكر…")
        self.set_state("thinking")
        self._thinking = self.chat.add("بيفكر…", "tool")
        self._reply_bubble = None
        self._stream_text = ""
        self._tts_buffer = ""
        self._worker = AskWorker(self.brain, question, screen)
        self._worker.delta.connect(self.on_delta)
        self._worker.done.connect(self.on_answer)
        self._worker.status.connect(self.set_status)
        self._worker.start()

    def on_delta(self, chunk: str) -> None:
        if not chunk:
            return
        if self._reply_bubble is None:
            self.chat.remove(getattr(self, "_thinking", None))
            self._thinking = None
            self._reply_bubble = self.chat.add("", "bot")
        self._stream_text += chunk
        self._reply_bubble.set_text(self._stream_text)
        self.chat.scroll_bottom()
        self.set_state("speaking")
        if self.cfg.get("voice_reply"):
            self._speak_stream()

    def _speak_stream(self) -> None:
        """Say each finished sentence while the rest is still being written."""
        text = self._stream_text[len(self._spoken or ""):]
        cut = max(text.rfind("."), text.rfind("!"), text.rfind("?"),
                  text.rfind("؟"), text.rfind(chr(10)))
        if cut >= 14:
            piece = text[:cut + 1].strip()
            self._spoken = (self._spoken or "") + text[:cut + 1]
            if piece:
                self.speaker.say(piece, enabled=True)

    def on_answer(self, result: dict) -> None:
        self.chat.remove(getattr(self, "_thinking", None))
        self._thinking = None
        text = (result.get("text") or "").strip()
        if not text:
            text = "الموديل رجع رد فاضي. جرب تاني — ولو بتتكرر ابعتلي jarvis.log."
        if self._reply_bubble is not None:
            self._reply_bubble.set_text(text)
            self._reply_bubble = None
        else:
            self.add_message(text, "bot")
        if self.cfg.get("voice_reply") and not result.get("error"):
            tail = text[len(self._spoken or ""):].strip()
            if tail:
                self.speaker.say(tail, enabled=True)
        self._spoken = ""
        self.set_busy(False)
        first = result.get("ttft_ms") or 0
        total = result.get("total_ms") or result.get("ms") or 0
        if total:
            label = f"{self._ready_text()} • أول كلمة {first / 1000:.1f}s • الإجابة {total / 1000:.1f}s"
            self.set_status(label)
        if result.get("error"):
            self.set_state("error")
            QTimer.singleShot(4000, lambda: self.set_state("idle"))
        else:
            self.set_state("speaking")
            QTimer.singleShot(2600, lambda: self.set_state("idle"))

    # ------------------------------------------------------------------ voice
    def start_listening(self) -> None:
        if self._busy or self._listen_worker is not None:
            return
        self.set_status("بسمعك… اتكلم")
        self.set_state("listening")
        self.mic_button.setEnabled(False)
        self._listen_worker = ListenWorker(self.cfg.get("groq_key", ""))
        self._listen_worker.heard.connect(self.on_heard)
        self._listen_worker.start()

    def on_heard(self, text: str) -> None:
        self._listen_worker = None
        self.mic_button.setEnabled(True)
        if not text:
            self.set_status("مسمعتش حاجة — جرب تاني")
            self.set_state("error")
            QTimer.singleShot(2000, lambda: self.set_state("idle"))
            return
        self.input.setText(text)
        self.submit()

    def ask_screen(self) -> None:
        if self._busy:
            return
        self.submit("بص على الشاشة وقوللي فيها إيه.", screen=True)

    # --------------------------------------------------------------- settings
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
            self.toggle_orb(bool(self.cfg.get("orb_visible")))
            self._start_telegram()
            if getattr(self, "orb_action", None) is not None:
                self.orb_action.setChecked(bool(self.cfg.get("orb_visible")))
            self.add_message("تمام، الإعدادات اتحفظت.", "tool")

    def ask_confirm(self, reason: str, command: str) -> bool:
        """Block the worker thread until the owner answers in the window."""
        if self.headless:
            return False
        holder = {"ok": False}
        event = threading.Event()

        def show() -> None:
            self.show_window()
            dialog = ConfirmDialog(reason, command, self)
            holder["ok"] = dialog.exec_() == QDialog.Accepted
            event.set()

        QTimer.singleShot(0, show)
        event.wait(120)
        return holder["ok"]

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

    def closeEvent(self, event) -> None:      # closing hides to the tray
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
    window.chat.clear_all()
    window.add_message("عايز أعرف إيه اللي على الشاشة دلوقتي", "user")
    window.add_message("على الشاشة برنامج VS Code مفتوح على ملف main.py، وفيه 3 أخطاء "
                       "في التيرمنال تحت. تحب أقرأهملك؟", "bot")
    window.add_message("اقرأ الملف اللي على الديسكتوب واسمه تقرير.pdf", "user")
    window.add_message("الملف 12 صفحة، أهم حاجة فيه إن مبيعات ديسمبر زادت 18% عن نوفمبر.",
                       "bot")
    window.set_status("جاهز • Gemini")
    window.resize(520, 700)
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
