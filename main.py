import ctypes
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import psutil
from PySide6.QtCore import QByteArray, Slot, QSize, QThread, Signal, QTimer, QVariantAnimation, QEasingCurve, QPropertyAnimation, QSettings, Qt, QUrl
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout,
    QLabel, QListWidget, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QSpinBox, QScrollArea, QStackedWidget, QSystemTrayIcon, QMenu, QVBoxLayout, QWidget
)

ACTIONS = ("Выключить ПК", "Перезагрузить", "Сон", "Гибернация", "Уведомление")
KV = re.compile(r'^\s*"([^"\n]+)"\s+"([^"\n]*)"', re.MULTILINE)
PATHS = re.compile(r'"path"\s+"([^"\n]+)"')


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    state: str
    progress: float | None = None
    detail: str = ""


class CompletionGuard:
    def __init__(self, seconds=90):
        self.seconds = seconds
        self.observed = set()
        self.since = None

    def update(self, games, running, now):
        games = {g.key: g for g in games}
        if not running:
            self.since = None
            return False
        for g in games.values():
            if g.state == "active":
                self.observed.add(g.key)
        if (not self.observed or not games
            or any(g.state != "complete" for g in games.values())
            or any(k not in games for k in self.observed)):
            self.since = None
            return False
        if self.since is None:
            self.since = now
        return now - self.since >= self.seconds


def steam_root():
    if os.name != "nt":
        raise RuntimeError("Для мониторинга Steam нужна Windows")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        return Path(winreg.QueryValueEx(key, "SteamPath")[0])


def scan_steam(root):
    roots = {root}
    config = root / "steamapps" / "libraryfolders.vdf"
    if config.exists():
        for path in PATHS.findall(config.read_text(encoding="utf-8-sig", errors="replace")):
            roots.add(Path(path.replace("\\\\", "\\")))
    games = []
    for folder in roots:
        apps = folder / "steamapps"
        if not apps.is_dir():
            raise OSError("Библиотека Steam недоступна: " + str(apps))
        for manifest in apps.glob("appmanifest_*.acf"):
            data = dict(KV.findall(manifest.read_text(encoding="utf-8-sig", errors="replace")))
            if "appid" not in data or "StateFlags" not in data:
                raise ValueError("Steam обновляет манифест: " + manifest.name)
            def n(key):
                return int(data.get(key, "0"))
            flags = n("StateFlags")
            total, done = n("BytesToDownload"), n("BytesDownloaded")
            stage, staged = n("BytesToStage"), n("BytesStaged")
            staging = apps / "downloading" / data["appid"]
            complete = flags == 4 and done >= total and staged >= stage and not staging.exists()
            if complete:
                state = "complete"
            elif flags & (16 | 32 | 128 | 256 | 512 | 1024 | 2048 | 65536 |
                          131072 | 262144 | 524288 | 1048576):
                state = "active"
            else:
                state = "uncertain"  # paused, queued, incomplete: never trigger
            progress = round(done / total * 100, 1) if total else None
            detail = ("Загрузка: %.0f / %.0f МБ  ·  Подготовка: %.0f / %.0f МБ"
                      % (done / 1048576, total / 1048576, staged / 1048576, stage / 1048576))
            games.append(Game(str(manifest), data.get("name", data["appid"]), state, progress, detail))
    return games


def steam_running():
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info.get("name") or "").lower() == "steam.exe":
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return False


def power(action, dry):
    if dry:
        return "Тест завершён — компьютер не выключался"
    if action == "Уведомление":
        return "Задача выполнена"
    if os.name != "nt":
        raise RuntimeError("Windows required")
    if action == "Выключить ПК":
        subprocess.run(["shutdown.exe", "/s", "/t", "0"], check=True)
    elif action == "Перезагрузить":
        subprocess.run(["shutdown.exe", "/r", "/t", "0"], check=True)
    elif action == "Гибернация":
        subprocess.run(["shutdown.exe", "/h"], check=True)
    elif action == "Сон":
        if not ctypes.windll.powrprof.SetSuspendState(False, False, False):
            raise OSError("Сон недоступен в настройках Windows")
    else:
        raise ValueError(action)
    return "Команда отправлена Windows"


class ScanWorker(QThread):
    completed = Signal(object, bool, object)

    def __init__(self, root, parent=None):
        super().__init__(parent)
        self.root = root

    def run(self):
        try:
            self.completed.emit(scan_steam(self.root), steam_running(), None)
        except Exception as e:
            self.completed.emit([], False, str(e))


STYLE = """
QWidget, QMainWindow { background:#0e1019; color:#f1efff; font-family:'Segoe UI'; font-size:14px; }
QLabel { background:transparent; }
QScrollArea { border:0; background:transparent; }
QScrollBar:vertical { width:9px; background:transparent; }
QScrollBar::handle:vertical { background:#747c93; border-radius:4px; min-height:25px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QCheckBox { background:transparent; }
QSpinBox::up-button, QSpinBox::down-button { width:22px; border:0; }
QComboBox::drop-down { border:0; width:26px; }
QFrame#titlebar { background:#0e1019; border-bottom:1px solid #2b3048; }
QPushButton#windowButton { padding:0; border:0; background:transparent; font-size:18px; }
QPushButton#windowButton:hover { background:#383e58; }
QFrame#sidebar { background:#151927; border:1px solid #252b40; border-radius:21px; }
QFrame#card { background:#1a1d2d; border:1px solid #2b3048; border-radius:20px; }
QLabel#brand { font-size:22px; font-weight:800; color:#d1c0ff; }
QLabel#heading { font-size:30px; font-weight:750; color:white; }
QLabel#title { font-size:19px; font-weight:700; color:white; }
QLabel#muted { color:#929ab7; font-size:13px; }
QLabel#accent { color:#b39aff; font-size:12px; font-weight:700; }
QLabel#percentage { font-size:45px; font-weight:800; color:#c1aaff; }
QPushButton { background:#272c40; color:#eeeaff; border:1px solid #3a3e55; border-radius:12px; padding:12px; font-weight:600; }
QPushButton:hover { background:#383e58; border-color:#6c5d91; }
QPushButton:pressed { background:#4e4269; }
QPushButton#primary { background:#7959d9; border:1px solid #a084f9; color:white; }
QPushButton#primary:hover { background:#906bf0; }
QPushButton#nav { background:transparent; border:0; padding:13px; text-align:left; color:#9da4c2; }
QPushButton#nav:hover { background:#252b42; color:white; }
QPushButton#nav:checked { color:#dccbff; background:#352947; border:1px solid #584473; }
QPushButton:disabled { color:#747c93; background:#242839; }
QComboBox, QSpinBox { background:#272c40; border:1px solid #434a66; border-radius:11px; padding:9px; min-height:27px; }
QComboBox QAbstractItemView { background:#252a3e; color:white; selection-background-color:#7453d1; }
QProgressBar { border:0; border-radius:5px; background:#33374e; max-height:10px; }
QProgressBar::chunk { background:#a68bff; border-radius:5px; }
QCheckBox { spacing:10px; }
QCheckBox::indicator { width:18px; height:18px; border:1px solid #6d7392; border-radius:5px; background:#252a3e; }
QCheckBox::indicator:checked { background:#9d7dff; }
QListWidget { background:#1a1d2d; border:1px solid #2b3048; border-radius:18px; padding:12px; }
QListWidget::item { padding:8px; }
"""


def nav_icon(index, color="#a99bcf"):
    paths = [
        '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
        '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
        '<circle cx="12" cy="12" r="3"/><path d="M12 2v4m0 12v4M2 12h4m12 0h4M5 5l3 3m8 8 3 3M5 19l3-3m8-8 3-3"/>',
        '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>'
    ]
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round">{paths[index]}</svg>'
    pix = QPixmap(24, 24)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return QIcon(pix)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Void Shutdown")
        self.resize(1080, 800)
        self.setMinimumSize(850, 620)
        self.setStyleSheet(STYLE)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowIcon(nav_icon(1))
        self.settings = QSettings("Void", "Void Shutdown")
        self.active = False
        self.mode = None
        self.deadline = None
        self.armed = False
        self.worker = None
        self.generation = 0
        self.next_poll = 0
        self.test_mode = True
        self._exiting = False
        self.last_error = ""
        self.build_ui()
        self.build_tray()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)
        self.log_event("Программа запущена. Тестовый режим включён.")

    def keep_awake(self, enabled):
        if os.name == "nt":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (1 if enabled else 0))

    def autorun_enabled(self):
        if os.name != "nt":
            return False
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                return bool(winreg.QueryValueEx(key, "VoidShutdown")[0])
        except OSError:
            return False

    def set_autorun(self, enabled):
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return
        import winreg
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                if enabled:
                    winreg.SetValueEx(key, "VoidShutdown", 0, winreg.REG_SZ, '"' + sys.executable + '"')
                else:
                    try:
                        winreg.DeleteValue(key, "VoidShutdown")
                    except FileNotFoundError:
                        pass
        except OSError as exc:
            QMessageBox.warning(self, "Автозапуск", str(exc))
            self.autorun.blockSignals(True)
            self.autorun.setChecked(self.autorun_enabled())
            self.autorun.blockSignals(False)

    def reset_preferences(self):
        self.theme.setCurrentText("Midnight")
        self.motion.setChecked(True)
        self.notifications.setChecked(True)
        self.minimize_tray.setChecked(True)
        self.awake.setChecked(True)
        self.interval.setValue(3)
        self.confirm.setValue(90)
        self.delay.setValue(60)
        self.dry.setChecked(True)

    def toggle_max(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def drag_window(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def apply_theme(self, name):
        palettes = {
            "Midnight": {},
            "AMOLED": {"#0e1019":"#080808","#151927":"#101010","#1a1d2d":"#151515","#272c40":"#222222"},
            "Dark": {"#0e1019":"#17191c","#151927":"#202328","#1a1d2d":"#25282e","#272c40":"#30343a"},
            "Purple": {"#0e1019":"#1b1428","#151927":"#251a35","#1a1d2d":"#30213f","#272c40":"#403050"},
            "Light": {"#0e1019":"#f4f5fa","#151927":"#e8eaf2","#1a1d2d":"#ffffff","#272c40":"#e1e4ef","#f1efff":"#202438","white":"#202438","#929ab7":"#505b75","#eeeaff":"#202438","#9da4c2":"#46516c","#d1c0ff":"#6244ac","#b39aff":"#6244ac","#c1aaff":"#6244ac","#dccbff":"#ffffff"}
        }
        style = STYLE
        for old, new in palettes.get(name, {}).items():
            style = style.replace(old, new)
        self.setStyleSheet(style)
        for i, button in enumerate(self.nav):
            button.setIcon(nav_icon(i, "#6244ac" if name == "Light" else "#a99bcf"))
        self.settings.setValue("theme", name)

    def text(self, value, kind="muted"):
        label = QLabel(value)
        label.setObjectName(kind)
        label.setWordWrap(True)
        return label

    def newpage(self, title, subtitle):
        p = QWidget()
        layout = QVBoxLayout(p)
        layout.setContentsMargins(0, 3, 8, 7)
        layout.setSpacing(17)
        layout.addWidget(self.text(title, "heading"))
        layout.addWidget(self.text(subtitle))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(p)
        self.pages.addWidget(scroll)
        return layout

    def newcard(self, parent, heading=None):
        card = QFrame(objectName="card")
        content = QVBoxLayout(card)
        content.setContentsMargins(24, 21, 24, 23)
        content.setSpacing(13)
        if heading:
            content.addWidget(self.text(heading, "title"))
        parent.addWidget(card)
        return content

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        titlebar = QFrame(objectName='titlebar')
        top = QHBoxLayout(titlebar)
        top.setContentsMargins(18, 4, 6, 4)
        top.addWidget(self.text('VOID / Shutdown', 'accent'))
        top.addStretch()
        for label, callback in [('—', self.showMinimized), ('□', self.toggle_max), ('×', self.close)]:
            b = QPushButton(label, objectName='windowButton')
            b.setFixedSize(40, 32)
            b.clicked.connect(callback)
            top.addWidget(b)
        titlebar.mousePressEvent = self.drag_window
        titlebar.mouseDoubleClickEvent = lambda event: self.toggle_max()
        outer.addWidget(titlebar)
        body = QWidget()
        outer.addWidget(body, 1)
        horizontal = QHBoxLayout(body)
        horizontal.setContentsMargins(20, 20, 20, 20)
        horizontal.setSpacing(22)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(218)
        s = QVBoxLayout(sidebar)
        s.setContentsMargins(17, 23, 17, 18)
        s.setSpacing(8)
        s.addWidget(self.text("◈ VOID", "brand"))
        s.addWidget(self.text("S H U T D O W N", "accent"))
        s.addSpacing(30)
        self.pages = QStackedWidget()
        self.nav = []
        for index, title in enumerate(("Обзор", "Таймер", "Активность", "Настройки", "О приложении")):
            button = QPushButton(title, objectName="nav")
            button.setIcon(nav_icon(index))
            button.setIconSize(QSize(20, 20))
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: self.show_page(i))
            s.addWidget(button)
            self.nav.append(button)
        s.addStretch()
        s.addWidget(self.text("●  LOCAL  ·  WINDOWS", "accent"))
        s.addWidget(self.text("v1.1  ·  STEAM BETA"))
        horizontal.addWidget(sidebar)
        horizontal.addWidget(self.pages, 1)

        overview = self.newpage("Мониторинг загрузок", "Устанавливай игры ночью без лишней работы компьютера")
        card = self.newcard(overview)
        card.addWidget(self.text("STEAM  /  МОНИТОРИНГ ИГР", "accent"))
        self.status = self.text("Готов к работе", "title")
        card.addWidget(self.status)
        self.game = self.text("Начни установку игры в Steam, затем включи мониторинг")
        card.addWidget(self.game)
        self.percent = self.text("—", "percentage")
        card.addWidget(self.percent)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        card.addWidget(self.bar)
        self.detail = self.text("Процент — скачивание, не полная установка")
        card.addWidget(self.detail)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(650)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(lambda v: self.bar.setValue(int(v)))

        metrics = QHBoxLayout()
        self.metric_labels = []
        for title in ("СКОРОСТЬ STEAM", "АКТИВНЫЕ ИГРЫ", "РЕЖИМ"):
            frame = QFrame(objectName="card")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(15, 10, 15, 10)
            layout.addWidget(self.text(title, "accent"))
            value = self.text("—", "title")
            layout.addWidget(value)
            self.metric_labels.append(value)
            metrics.addWidget(frame, 1)
        overview.addLayout(metrics)
        self.previous_sample = None
        controls = self.newcard(overview, "Действие после установки")
        controls.addWidget(self.text("ДЕЙСТВИЕ", "accent"))
        self.action = QComboBox()
        self.action.addItems(ACTIONS)
        self.action.setCurrentText(str(self.settings.value("action", ACTIONS[0])))
        controls.addWidget(self.action)
        controls.addWidget(self.text("ЗАДЕРЖКА ПОСЛЕ ЗАВЕРШЕНИЯ (СЕК)", "accent"))
        self.delay = QSpinBox()
        self.delay.setRange(15, 3600)
        self.delay.setValue(int(self.settings.value("delay", 60)))
        controls.addWidget(self.delay)
        self.dry = QCheckBox("Тестовый режим: не выключать ПК")
        self.dry.setChecked(True)
        controls.addWidget(self.dry)
        row = QHBoxLayout()
        self.start = QPushButton("▶  Мониторить Steam", objectName="primary")
        self.start.clicked.connect(self.start_steam)
        row.addWidget(self.start, 2)
        cancel = QPushButton("Отменить")
        cancel.clicked.connect(self.cancel)
        row.addWidget(cancel, 1)
        overview.addLayout(row)
        overview.addStretch()

        timer_page = self.newpage("Таймер", "Выполни действие через указанное время")
        c = self.newcard(timer_page, "Ручное завершение работы")
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 10080)
        self.minutes.setValue(60)
        self.minutes.setSuffix(" мин")
        c.addWidget(self.minutes)
        b = QPushButton("▶  Запустить таймер", objectName="primary")
        b.clicked.connect(self.start_timer)
        c.addWidget(b)
        b = QPushButton("Отменить")
        b.clicked.connect(self.cancel)
        c.addWidget(b)
        c.addWidget(self.text("Действие и тестовый режим выбираются на главной странице."))
        timer_page.addStretch()

        activity = self.newpage("Активность", "События текущего сеанса")
        self.events = QListWidget()
        activity.addWidget(self.events, 1)
        clear = QPushButton("Очистить журнал")
        clear.clicked.connect(self.events.clear)
        activity.addWidget(clear)

        prefs = self.newpage("Настройки", "Дополнительные меры безопасности")
        c = self.newcard(prefs, "Подтверждение окончания установки")
        c.addWidget(self.text("ПЕРИОД ПРОВЕРКИ (СЕК)", "accent"))
        self.confirm = QSpinBox()
        self.confirm.setRange(30, 600)
        self.confirm.setValue(int(self.settings.value("confirm", 90)))
        c.addWidget(self.confirm)
        c.addWidget(self.text("При паузе, ошибке, закрытии Steam или непонятном состоянии выключение блокируется."))
        c.addWidget(self.text("Тестовый режим включается заново при каждом запуске."))
        appearance = self.newcard(prefs, "Оформление и поведение")
        self.theme = QComboBox()
        self.theme.addItems(["Midnight", "AMOLED", "Dark", "Purple", "Light"])
        self.theme.setCurrentText(str(self.settings.value("theme", "Midnight")))
        appearance.addWidget(self.theme)
        self.theme.currentTextChanged.connect(self.apply_theme)
        self.apply_theme(self.theme.currentText())
        self.motion = QCheckBox("Анимации интерфейса")
        self.notifications = QCheckBox("Уведомления Windows")
        self.minimize_tray = QCheckBox("Сворачивать в трей при закрытии")
        for key, control in [("motion", self.motion), ("notifications", self.notifications), ("tray", self.minimize_tray)]:
            control.setChecked(self.settings.value(key, True, type=bool))
            control.toggled.connect(lambda value, k=key: self.settings.setValue(k, value))
            appearance.addWidget(control)
        self.interval = QSpinBox()
        self.interval.setRange(2, 15)
        self.interval.setSuffix(" сек")
        self.interval.setValue(self.settings.value("interval", 3, type=int))
        self.interval.valueChanged.connect(lambda v: self.settings.setValue("interval", v))
        appearance.addWidget(self.text("Интервал мониторинга"))
        appearance.addWidget(self.interval)
        system = self.newcard(prefs, "Система")
        self.awake = QCheckBox("Не давать компьютеру уснуть во время задачи")
        self.awake.setChecked(self.settings.value("awake", True, type=bool))
        self.awake.toggled.connect(lambda v: self.settings.setValue("awake", v))
        self.awake.toggled.connect(lambda v: self.keep_awake(self.active and v))
        system.addWidget(self.awake)
        self.autorun = QCheckBox("Запускать вместе с Windows")
        self.autorun.setEnabled(os.name == "nt" and getattr(sys, "frozen", False))
        self.autorun.setChecked(self.autorun_enabled())
        self.autorun.toggled.connect(self.set_autorun)
        system.addWidget(self.autorun)
        system.addWidget(self.text("Автозапуск открывает приложение, но не запускает выключение автоматически."))
        reset = QPushButton("Сбросить оформление и настройки")
        reset.clicked.connect(self.reset_preferences)
        system.addWidget(reset)
        prefs.addStretch()

        info = self.newpage("О приложении", "Void Shutdown 1.1")
        c = self.newcard(info, "Локальное приложение")
        c.addWidget(self.text("Прогресс определяется по манифестам Steam. Это экспериментальный метод, а не официальный API Steam."))
        c.addWidget(self.text("Другие игровые лаунчеры пока не поддерживаются. Перед включением выключения проверь работу с реальной загрузкой."))
        project = self.newcard(info, "Проект и разработчик")
        project.addWidget(self.text("Kalpak778 · Windows 10/11 · Python / Qt"))
        project.addWidget(self.text("Все проверки выполняются локально. Steam Beta: подтверждение установки и отменяемый отсчёт."))
        for title, url in [("Исходный код", "https://github.com/Kalpak778/Void-Shutdown"), ("Релизы и обновления", "https://github.com/Kalpak778/Void-Shutdown/releases"), ("Сообщить об ошибке", "https://github.com/Kalpak778/Void-Shutdown/issues")]:
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, u=url: __import__("webbrowser").open(u))
            project.addWidget(button)
        support = self.newcard(info, "Поблагодарить автора")
        support.addWidget(self.text("Поддержи развитие проекта: предложи улучшение, сообщи об ошибке или поставь звезду на GitHub."))
        star = QPushButton("Открыть проект на GitHub")
        star.clicked.connect(lambda: __import__("webbrowser").open("https://github.com/Kalpak778/Void-Shutdown"))
        support.addWidget(star)
        project.addWidget(self.text("Что нового в 1.1: темы, собственная панель окна, телеметрия, настройки питания и автозапуска."))
        info.addStretch()
        self.show_page(0)

    def build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#c2afff"), 6))
        painter.drawArc(12, 12, 40, 40, 50 * 16, 260 * 16)
        painter.drawLine(32, 7, 32, 31)
        painter.end()
        self.tray = QSystemTrayIcon(QIcon(pixmap), self)
        menu = QMenu()
        open_action = QAction("Открыть", self)
        open_action.triggered.connect(self.restore)
        menu.addAction(open_action)
        stop_action = QAction("Отменить мониторинг", self)
        stop_action.triggered.connect(self.cancel)
        menu.addAction(stop_action)
        exit_action = QAction("Выход", self)
        exit_action.triggered.connect(self.quit)
        menu.addAction(exit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.restore() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def notify(self, msg):
        if self.tray and self.notifications.isChecked():
            self.tray.showMessage("Void Shutdown", msg)

    def show_page(self, index):
        self.pages.setCurrentIndex(index)
        for i, button in enumerate(self.nav):
            button.setChecked(i == index)
        if hasattr(self, "motion") and not self.motion.isChecked():
            if self.pages.currentWidget().graphicsEffect() is not None:
                self.pages.currentWidget().graphicsEffect().setOpacity(1.0)
            return
        if hasattr(self, "fade"):
            self.fade.stop()
            previous = getattr(self, "_fade_widget", None)
            if previous is not None and previous.graphicsEffect() is not None:
                previous.graphicsEffect().setOpacity(1.0)
        widget = self.pages.currentWidget()
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        self._fade_widget = widget
        self.fade = QPropertyAnimation(effect, b"opacity", self)
        self.fade.setDuration(330)
        self.fade.setStartValue(0.15)
        self.fade.setEndValue(1.0)
        self.fade.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.fade.start()

    def log_event(self, message):
        self.events.insertItem(0, time.strftime("%H:%M:%S") + "   " + message)
        if self.events.count() > 300:
            self.events.takeItem(self.events.count() - 1)

    def display_progress(self, pct):
        self.anim.stop()
        if not self.motion.isChecked():
            self.bar.setValue(int(10 * (pct or 0)))
        self.percent.setText("—" if pct is None else f"{pct:.1f}%")
        self.anim.setStartValue(self.bar.value())
        self.anim.setEndValue(int(10 * (pct or 0)))
        if self.motion.isChecked():
            self.anim.start()

    def cancel(self):
        self.keep_awake(False)
        self.active = False
        self.generation += 1
        self.mode = None
        self.deadline = None
        self.armed = False
        self.start.setEnabled(True)
        self.previous_sample = None
        for label in self.metric_labels:
            label.setText("—")
        self.status.setText("Мониторинг остановлен")
        self.log_event("Задача остановлена")

    def prepare(self, mode):
        if not self.dry.isChecked():
            confirm = QMessageBox.question(
                self, "Внимание", "Тестовый режим выключен. Разрешить реальное действие питания после завершения? Сохрани документы.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return False
        self.cancel()
        self.active = True
        self.keep_awake(self.awake.isChecked())
        self.mode = mode
        self.chosen = self.action.currentText()
        self.test_mode = self.dry.isChecked()
        self.start.setEnabled(False)
        self.show_page(0)
        return True

    def start_steam(self):
        try:
            root = steam_root()
            if not (root / "steamapps").is_dir():
                raise OSError("Папка Steam/steamapps не найдена")
        except Exception as exc:
            QMessageBox.warning(self, "Steam", str(exc))
            return
        if self.prepare("steam"):
            self.root = root
            self.guard = CompletionGuard(self.confirm.value())
            self.next_poll = 0
            self.status.setText("Ищу активные установки")
            self.log_event("Запущен мониторинг Steam")
            self.notify("Мониторинг запущен")

    def start_timer(self):
        if self.prepare("timer"):
            self.deadline = time.monotonic() + 60 * self.minutes.value()
            self.armed = True
            self.log_event("Запущен ручной таймер")

    def poll(self):
        if self.worker is not None:
            return
        worker = ScanWorker(self.root, self)
        self.worker = worker
        generation = self.generation
        worker.generation = generation
        worker.completed.connect(self.receive_worker, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self.worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.start()
        self.next_poll = time.monotonic() + self.interval.value()

    @Slot(object, bool, object)
    def receive_worker(self, games, running, err):
        worker = self.sender()
        if worker is not None:
            self.received(games, running, err, worker.generation)

    @Slot()
    def worker_finished(self):
        worker = self.sender()
        if worker is not None:
            self.clear_worker(worker)

    def clear_worker(self, worker):
        if self.worker is worker:
            self.worker = None
        worker.deleteLater()

    def received(self, games, running, err, generation):
        if generation != self.generation or not self.active or self.mode != "steam":
            return
        now = time.monotonic()
        if err:
            self.guard.since = None
            self.deadline = None
            self.armed = False
            self.status.setText("Ошибка проверки — действие заблокировано")
            self.game.setText(str(err))
            if err != self.last_error:
                self.log_event("Ошибка: " + str(err))
                self.last_error = err
            return
        completed = self.guard.update(games, running, now)
        active = [g for g in games if g.state == "active"]
        observed = [g for g in games if g.key in self.guard.observed]
        uncertain = [g for g in games if g.state == "uncertain"]
        selected = (active or observed or uncertain or [None])[0]
        self.metric_labels[1].setText(str(len(active)))
        self.metric_labels[2].setText("Тест" if self.test_mode else "Активен")
        sample = None
        if selected and selected.state == "active":
            match = re.search(r"Загрузка: (\d+) / (\d+)", selected.detail)
            if match:
                sample = (selected.key, int(match.group(1)), now)
        speed = None
        if sample and self.previous_sample and sample[0] == self.previous_sample[0] and now > self.previous_sample[2]:
            speed = max(0, (sample[1] - self.previous_sample[1]) / (now - self.previous_sample[2]))
        self.previous_sample = sample
        self.metric_labels[0].setText("—" if speed is None else f"≈ {speed:.1f} МБ/с")
        self.game.setText(selected.name if selected else "Ожидание активной загрузки")
        self.detail.setText(selected.detail if selected else "Нет обнаруженной установки")
        self.display_progress(selected.progress if selected else None)
        if not running:
            self.status.setText("Steam закрыт — выключение заблокировано")
        elif active:
            self.status.setText(f"Идёт загрузка / установка · {len(active)}")
        elif uncertain:
            self.status.setText("Пауза или неизвестный статус — ожидание")
        elif observed:
            self.status.setText("Подтверждение завершения")
        else:
            self.status.setText("Ожидание начала установки")
        if not completed:
            if self.armed:
                self.log_event("Завершение сброшено из-за изменения состояния")
            self.armed = False
            self.deadline = None
        elif self.armed and self.deadline is not None and now >= self.deadline:
            self.finish()
        elif not self.armed:
            self.armed = True
            self.deadline = now + self.delay.value()
            self.log_event("Завершение подтверждено. Начат обратный отсчёт.")
            self.notify("Игра установлена. Выключение можно отменить.")

    def tick(self):
        if not self.active:
            return
        now = time.monotonic()
        if self.mode == "steam" and now >= self.next_poll:
            self.poll()
        if self.deadline is not None:
            seconds = max(0, int(self.deadline - now + 0.99))
            self.status.setText(f"До действия: {seconds} сек. · Можно отменить")
            if seconds == 0 and self.armed and self.mode == "timer":
                self.finish()

    def finish(self):
        action, dry = self.chosen, self.test_mode
        self.cancel()
        try:
            msg = power(action, dry)
            self.status.setText(msg)
            self.log_event(msg)
            self.notify(msg)
            if dry or action == "Уведомление":
                QMessageBox.information(self, "Void Shutdown", msg)
        except Exception as err:
            QMessageBox.warning(self, "Ошибка питания", str(err))
            self.log_event("Ошибка питания: " + str(err))

    def closeEvent(self, event):
        if self._exiting:
            self.save()
            if self.tray:
                self.tray.hide()
            event.accept()
        elif self.active and self.tray and self.minimize_tray.isChecked():
            event.ignore()
            self.hide()
            self.notify("Мониторинг продолжает работать в трее")
        else:
            self.cancel()
            if self.worker and self.worker.isRunning():
                self.worker.wait()
            self.save()
            if self.tray:
                self.tray.hide()
            event.accept()

    def save(self):
        self.settings.setValue("action", self.action.currentText())
        self.settings.setValue("delay", self.delay.value())
        self.settings.setValue("confirm", self.confirm.value())

    def quit(self):
        self._exiting = True
        self.cancel()
        if self.worker and self.worker.isRunning():
            self.worker.wait()
        self.close()
        QApplication.quit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("Void Shutdown")
    window = Window()
    window.show()
    sys.exit(app.exec())
