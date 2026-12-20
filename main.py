"""Jarvis Desktop - entry point.

    Jarvis.exe              normal start (window on screen)
    Jarvis.exe --tray       start hidden in the notification area (used at boot)
    Jarvis.exe --demo       sample conversation in a live window
    Jarvis.exe --selftest DIR   draw every screen into DIR and exit (build check)
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _log_crash(exc_type, exc_value, exc_tb) -> None:
    try:
        from config import log
        log("CRASH: " + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    except Exception:
        pass
    sys.__excepthook__(exc_type, exc_value, exc_tb)


def main() -> int:
    # Before anything else: no Arabic text may reach the Windows console codec.
    import config as config_module
    config_module.utf8_stdio()
    import threading
    threading.excepthook = lambda args: config_module.log(
        f"thread crash: {args.exc_type.__name__}: {args.exc_value}")

    parser = argparse.ArgumentParser(prog="Jarvis", add_help=True)
    parser.add_argument("--tray", action="store_true", help="start hidden in the tray")
    parser.add_argument("--demo", action="store_true", help="show a sample conversation")
    parser.add_argument("--selftest", metavar="DIR", help="render the screens to DIR and exit")
    parser.add_argument("--version", action="store_true")
    args, _unknown = parser.parse_known_args()

    if args.version:
        from config import VERSION
        print(f"Jarvis {VERSION}")
        return 0

    # The self-test renders with the normal platform so the screenshots show the
    # real fonts; set JARVIS_OFFSCREEN=1 (or pass it from the build) to force
    # the headless platform when there is no desktop at all.
    if args.selftest and os.environ.get("JARVIS_OFFSCREEN") == "1":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    sys.excepthook = _log_crash

    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv[:1])
    try:                                   # the bundled Arabic font, everywhere
        import theme
        app.setStyleSheet(theme.QSS)
        if theme.install_fonts():
            from PyQt5.QtGui import QFont
            app.setFont(QFont(theme.FONT, 10))
    except Exception as exc:
        print(f"font load failed: {exc}")
    app.setApplicationName("Jarvis")
    app.setApplicationDisplayName("Jarvis")

    import theme
    app.setStyleSheet(theme.QSS)

    if args.selftest:
        from ui import render_screens
        return render_screens(args.selftest)

    if args.demo:
        from ui import run_demo
        run_demo()
        return app.exec_()

    # One Jarvis at a time: a second start just brings the first one forward.
    from PyQt5.QtNetwork import QLocalServer, QLocalSocket
    probe = QLocalSocket()
    probe.connectToServer("jarvis-desktop")
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(300)
        return 0

    server = QLocalServer()
    server.removeServer("jarvis-desktop")
    server.listen("jarvis-desktop")

    from config import Config, VERSION, log
    from ui import MainWindow, app_icon

    log(f"start v{VERSION} args={sys.argv[1:]}")
    cfg = Config()
    app.setWindowIcon(app_icon())
    window = MainWindow(cfg)

    def on_new_connection() -> None:
        connection = server.nextPendingConnection()
        if connection is not None:
            connection.readyRead.connect(lambda: window.show_window())
            connection.disconnected.connect(connection.deleteLater)

    server.newConnection.connect(on_new_connection)

    if args.tray:
        window.hide()
    else:
        window.show()

    if not cfg.get("first_run_done"):
        cfg.set("first_run_done", True)
        cfg.save()
        try:
            import tools as toolmod
            toolmod.set_autostart(bool(cfg.get("autostart")))
        except Exception as exc:
            log(f"autostart setup failed: {exc}")

    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
