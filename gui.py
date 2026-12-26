"""Mr.Reach Dubber Ultimate — កម្មវិធី GUI (PyQt5)

ប្រើ engine ដដែលនឹងកំណែ web: edge-tts / Gemini TTS, SRT → សំឡេង/វីដេអូ,
សំឡេង → SRT (បកប្រែ + ចាប់ភេទ), Merge វីដេអូ, Mute វីដេអូ។
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # Python ឯកជន (embeddable) មិនបន្ថែមថតកម្មវិធីខ្លួនឯង

from PyQt5.QtCore import QEvent, QObject, QSettings, Qt, QThread, QTime, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFontComboBox, QFormLayout, QFrame, QGraphicsDropShadowEffect, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow,
    QInputDialog, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QTimeEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import ads as ads_mod
import explorer as explorer_mod
import app as backend
import ffmpeg_setup
import licensing
import overlay
import srt_dub
import transcribe
import video_dub
import i18n
import overlay_stage
import theme
import updater
import video_merge
import watermark
import whisper_srt as whisper_mod
import funasr_srt as funasr_mod
import auto_pipeline
import logo_page as logo_page_mod
import simple_ui
import shell
import studio_page as studio_mod
import vector_fx
import vocal_remove
import sysmon
import setup_check
import health_check
import gemini_direct
import perf
import first_run
import softzoom
import tutorial
import gdrive

OUTPUT_DIR = backend.OUTPUT_DIR          # ថតលទ្ធផល — អ្នកប្រើអាចប្តូរបាន (set_output_dir)
DEFAULT_OUTPUT_DIR = backend.OUTPUT_DIR


def out_label():
    """ឈ្មោះខ្លីនៃថតលទ្ធផល សម្រាប់សារ (ឧ. "outputs")"""
    return os.path.basename(os.path.normpath(OUTPUT_DIR)) or OUTPUT_DIR
GENDER_KM = {"female": "ស្រី", "male": "ប្រុស"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts"}
VIDEO_FILTER = "វីដេអូ (*.mp4 *.mkv *.mov *.avi *.webm *.flv *.m4v *.ts);;ឯកសារទាំងអស់ (*)"
MEDIA_FILTER = ("សំឡេង/វីដេអូ (*.mp3 *.wav *.m4a *.aac *.ogg *.flac *.mp4 *.mkv *.mov *.avi *.webm);;"
                "ឯកសារទាំងអស់ (*)")
FALLBACK_EDGE_VOICES = [
    {"name": "km-KH-SreymomNeural", "locale": "km-KH", "gender": "Female"},
    {"name": "km-KH-PisethNeural", "locale": "km-KH", "gender": "Male"},
]


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def fmt_ms(ms):
    s, ms = divmod(int(ms), 1000)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_size(b):
    return f"{b / 1e9:.2f} GB" if b > 1e9 else f"{b / 1e6:.1f} MB"


def fmt_dur(sec):
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}"


def open_path(path):
    if os.path.exists(path):
        os.startfile(path)


def reveal(path):
    """បើក Explorer ហើយជ្រើសឯកសារ"""
    if os.path.isfile(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif os.path.isdir(path):
        os.startfile(path)


def cues_to_srt(cues):
    blocks = []
    for i, c in enumerate(cues, 1):
        label = GENDER_KM.get(c.get("gender") or "")
        text = f"({label}) {c['text']}" if label else c["text"]
        blocks.append(f"{i}\n{fmt_ms(c['start'])} --> {fmt_ms(c['end'])}\n{text}\n")
    return "\n".join(blocks)


class Worker(QThread):
    """ដំណើរការមុខងារយឺតនៅ background ដើម្បីកុំឱ្យផ្ទាំងកម្មវិធីគាំង"""
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa: BLE001 — បង្ហាញកំហុសទៅអ្នកប្រើ
            self.failed.emit(str(e) or type(e).__name__)


class FileListBox(QWidget):
    """បញ្ជីឯកសារដែលអាចបន្ថែម លុប និងអូសប្តូរលំដាប់ (សម្រាប់ Merge / Mute)"""

    def __init__(self, dialog_title, sort=True):
        super().__init__()
        self.dialog_title, self.sort = dialog_title, sort
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        buttons = QHBoxLayout()
        for text, fn in [("➕ បន្ថែម", self.add), ("↑", lambda: self.move(-1)), ("↓", lambda: self.move(1)),
                         ("✕ លុប", self.remove), ("តម្រៀបតាមឈ្មោះ", self.sort_items), ("សម្អាត", self.list.clear)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        buttons.addStretch()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(buttons)
        lay.addWidget(self.list)

    def paths(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def add_paths(self, paths):
        existing = set(self.paths())
        for p in sorted(paths, key=lambda p: natural_key(os.path.basename(p))) if self.sort else paths:
            if p not in existing:
                self.list.addItem(os.path.basename(p))
                self.list.item(self.list.count() - 1).setData(Qt.UserRole, p)
                self.list.item(self.list.count() - 1).setToolTip(p)

    def add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, self.dialog_title, "", VIDEO_FILTER)
        self.add_paths(paths)

    def move(self, step):
        row = self.list.currentRow()
        if row < 0 or not 0 <= row + step < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(row + step, item)
        self.list.setCurrentRow(row + step)

    def remove(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))

    def sort_items(self):
        paths = self.paths()
        self.list.clear()
        self.add_paths(paths)


class OverlayConfirmDialog(QDialog):
    """បង្ហាញ Logo / Lower third លើវីដេអូពិត មុនពេលចាប់ផ្តើម — OK ទើបដំណើរការ"""
    EDIT = 2  # លទ្ធផល: ទៅកែការកំណត់

    def __init__(self, parent, videos, specs, ads=None):
        """videos = [(ឈ្មោះ, path), ...] — Auto មានច្រើន (Folder នីមួយៗ) អាចជ្រើសមើលម្តងមួយ"""
        super().__init__(parent)
        self.videos, self.video, self.specs, self._workers = videos, videos[0][1], specs, []
        self.setWindowTitle("ពិនិត្យ Logo / Lower third")
        self.resize(880, 640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        title = QLabel("🎬 ពិនិត្យ Logo / Lower third / Ads មុនចាប់ផ្តើម")
        title.setStyleSheet("font-size:13pt; font-weight:bold")
        lay.addWidget(title)
        top = QHBoxLayout()
        top.addWidget(QLabel("វីដេអូ:"))
        self.pick = QComboBox()
        for name, path in videos:
            self.pick.addItem(name, path)
        self.pick.setEnabled(len(videos) > 1)
        top.addWidget(self.pick, 1)
        self.orient = QLabel()
        self.orient.setProperty("role", "muted")
        top.addWidget(self.orient)
        lay.addLayout(top)

        self.image = QLabel("⏳ កំពុងគូររូបមើលជាមុន...")
        self.image.setObjectName("stageLabel")
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setMinimumHeight(300)
        self.image.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.image, 1)
        self._pixmap = None

        for spec in specs:
            name = ("💧 Watermark" if spec.get("watermark") else
                    "📺 Lower third" if spec.get("mode") == "timed" else "🏷 Logo")
            line = QLabel(f"<b>{name}</b> — {spec.get('label') or os.path.basename(spec['path'])}<br>"
                          f"<span style='color:{theme.C['muted']}'>{overlay.summary(spec)}</span>")
            line.setWordWrap(True)
            lay.addWidget(line)
        if ads:
            scope = "ក្នុងផ្នែកនីមួយៗ" if ads["per_part"] else "នៃវីដេអូទាំងមូល"
            line = QLabel(f"<b>📢 Ads</b> — {ads_mod.describe(ads)}<br>"
                          f"<span style='color:{theme.C['muted']}'>{scope} · សំឡេង {ads['volume']}%</span>")
            line.setWordWrap(True)
            lay.addWidget(line)

        self.clip_status = QLabel("ចុច ▶ ដើម្បីមើលវីដេអូ Preview ខ្លី (~10វិ) — Lower third លេចនៅវិនាទីទី 1")
        self.clip_status.setProperty("role", "muted")
        self.clip_status.setWordWrap(True)
        lay.addWidget(self.clip_status)

        row = QHBoxLayout()
        self.btn_clip = QPushButton("▶ មើល Preview វីដេអូ")
        self.btn_clip.clicked.connect(self._make_clip)
        self.btn_clip.setVisible(bool(specs))  # មានតែ Ads → គ្មានអ្វីដាក់លើវីដេអូ
        self.clip_status.setVisible(bool(specs))
        edit = QPushButton("✏️ កែទីតាំង")
        edit.clicked.connect(lambda: self.done(self.EDIT))
        cancel = QPushButton("បោះបង់")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("✓ OK — ចាប់ផ្តើម")
        ok.setObjectName("primary")
        ok.setMinimumHeight(42)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        for b in (self.btn_clip, edit, cancel, ok):
            b.setCursor(Qt.PointingHandCursor)
        row.addWidget(self.btn_clip)
        row.addWidget(edit)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

        self.pick.currentIndexChanged.connect(self._video_changed)
        self._video_changed()

    def _video_changed(self):
        self.video = self.pick.currentData()
        try:
            self.orient.setText(f"📐 {overlay.orientation(self.video)}")
        except Exception:  # noqa: BLE001
            self.orient.setText("")
        self._pixmap = None
        self.image.setPixmap(QPixmap())
        self.image.setText("⏳ កំពុងគូររូបមើលជាមុន...")
        video, specs = self.video, self.specs
        out = os.path.join(tempfile.gettempdir(), f"khmer_tts_confirm_{self.pick.currentIndex()}.png")
        self._run(lambda: overlay.render_preview(video, specs, out),
                  lambda path: self._show_image(path) if video == self.video else None,
                  lambda e: self.image.setText(f"⚠ មើលជាមុនមិនបាន\n{e[-200:]}"))

    def _run(self, fn, on_done, on_fail):
        worker = Worker(fn)
        worker.done.connect(on_done)
        worker.failed.connect(on_fail)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
        self._workers.append(worker)
        worker.start()

    def _show_image(self, path):
        self._pixmap = QPixmap(path)
        self._fit()

    def _fit(self):
        if self._pixmap and not self._pixmap.isNull():
            self.image.setPixmap(self._pixmap.scaled(self.image.contentsRect().size(), Qt.KeepAspectRatio,
                                                     Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit)

    def _make_clip(self):
        self.btn_clip.setEnabled(False)
        self.btn_clip.setText("⏳ កំពុងបង្កើត...")
        out = os.path.join(tempfile.gettempdir(), f"khmer_tts_preview_{int(time.time())}.mp4")

        def done(path):
            self.btn_clip.setEnabled(True)
            self.btn_clip.setText("▶ មើលម្តងទៀត")
            self.clip_status.setText("✓ បានបើកក្នុងកម្មវិធីមើលវីដេអូ — បើពេញចិត្ត ចុច OK")
            open_path(path)

        def failed(e):
            self.btn_clip.setEnabled(True)
            self.btn_clip.setText("▶ មើល Preview វីដេអូ")
            self.clip_status.setText(f"⚠ បង្កើត Preview មិនបាន: {e[-200:]}")

        video = self.video
        self._run(lambda: overlay.render_preview_clip(video, self.specs, out), done, failed)

    def done(self, result):
        for w in list(self._workers):  # រង់ចាំ ffmpeg កុំឱ្យ QThread ត្រូវបំផ្លាញពេលកំពុងដំណើរការ
            w.wait(15000)
        super().done(result)


ADMIN_TG = "sovanreachny"  # Telegram របស់ Admin (ជំនួយ / សួរព័ត៌មាន)
BUY_BOT = "Reachcashier_bot"  # Telegram bot លក់ License (license_bot.py របស់ម្ចាស់)


class ActivationDialog(QDialog):
    """បញ្ចូល License key — បង្ហាញពេលបើកកម្មវិធីបើមិនទាន់មាន key ត្រឹមត្រូវ"""

    def __init__(self, parent=None, error=""):
        super().__init__(parent)
        self.setWindowTitle("Mr.Reach Dubber Ultimate — License")
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        title = QLabel("🔑 បើកដំណើរការ Mr.Reach Dubber Ultimate")
        title.setStyleSheet("font-size:15pt; font-weight:bold")
        lay.addWidget(title)
        intro = QLabel("កម្មវិធីនេះត្រូវការ License key។ ផ្ញើ <b>Machine code</b> ខាងក្រោមទៅម្ចាស់កម្មវិធី "
                       "ដើម្បីទទួលបាន key សម្រាប់កុំព្យូទ័រនេះ។")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        lay.addWidget(QLabel("Machine code"))
        row = QHBoxLayout()
        code = QLineEdit(licensing.machine_code())
        code.setReadOnly(True)
        code.setStyleSheet("font-size:14pt; font-weight:bold; letter-spacing:2px")
        row.addWidget(code, 1)
        copy = QPushButton("📋 Copy")
        copy.clicked.connect(lambda: (QApplication.clipboard().setText(code.text()), copy.setText("✓ Copied")))
        row.addWidget(copy)
        lay.addLayout(row)

        lay.addWidget(QLabel("License key"))
        krow = QHBoxLayout()
        self.key = QPlainTextEdit()
        self.key.setPlaceholderText("បិទភ្ជាប់ key នៅទីនេះ (AT1-...)")
        self.key.setMaximumHeight(80)
        krow.addWidget(self.key, 1)
        paste = QPushButton("📥 Paste")
        paste.clicked.connect(lambda: self.key.setPlainText(QApplication.clipboard().text()))
        krow.addWidget(paste)
        lay.addLayout(krow)

        self.error = QLabel(error)
        self.error.setProperty("role", "error")
        self.error.setWordWrap(True)
        self.error.setVisible(bool(error))
        lay.addWidget(self.error)

        buttons = QHBoxLayout()
        buy = QPushButton("🛒 ទិញ License (Telegram)")
        buy.setMinimumHeight(42)
        buy.setToolTip("Copy Machine code ហើយបើក Telegram bot — ជ្រើសកញ្ចប់ · Paste Machine code · បង់តាម ABA → ទទួល key ភ្លាម")
        buy.clicked.connect(lambda: (QApplication.clipboard().setText(code.text()),
                                     __import__("webbrowser").open(f"https://t.me/{BUY_BOT}")))
        buttons.addWidget(buy)
        ask = QPushButton("💬 ទាក់ទង Admin")
        ask.setMinimumHeight(42)
        ask.setToolTip(f"បើក Telegram របស់ Admin (@{ADMIN_TG})")
        ask.clicked.connect(lambda: __import__("webbrowser").open(f"https://t.me/{ADMIN_TG}"))
        buttons.addWidget(ask)
        buttons.addStretch()
        quit_btn = QPushButton("ចាកចេញ")
        quit_btn.clicked.connect(self.reject)
        ok = QPushButton("✓ Activate")
        ok.setObjectName("primary")
        ok.setMinimumHeight(42)
        ok.setDefault(True)
        ok.clicked.connect(self._activate)
        buttons.addWidget(quit_btn)
        buttons.addWidget(ok)
        lay.addLayout(buttons)

    def _activate(self):
        try:
            info = licensing.activate(self.key.toPlainText())
        except licensing.LicenseError as e:
            self.error.setText(f"✕ {e}")
            self.error.setVisible(True)
            return
        QMessageBox.information(self, "License", f"✓ បើកដំណើរការរួចរាល់\n\n{licensing.describe(info)}")
        self.accept()


def ensure_license(parent=None):
    """True បើកុំព្យូទ័រនេះមាន License ត្រឹមត្រូវ (ឬអ្នកប្រើបញ្ចូល key ត្រឹមត្រូវ)"""
    ok, _, error = licensing.status()
    return ok or ActivationDialog(parent, error).exec_() == QDialog.Accepted


class _DropFilter(QObject):
    """អូសឯកសារ (ពី 📂 Explorer ឬ Windows Explorer) ទម្លាក់ចូលផ្ទាំង → MainWindow._explorer_use"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win

    def watch(self, root):
        for w in [root, *root.findChildren(QWidget)]:
            if w is root or isinstance(w, (QLineEdit, QListWidget, QTableWidget, QPlainTextEdit)):
                target = w.viewport() if hasattr(w, "viewport") else w
                target.setAcceptDrops(True)
                target.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop) and event.mimeData().hasUrls():
            if kind == QEvent.Drop:
                paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
                target = obj if isinstance(obj, QLineEdit) else None
                QTimer.singleShot(0, lambda: self.win._explorer_use(paths, target))  # បន្ទាប់ពី drag ចប់
            event.acceptProposedAction()
            return True
        return False


class MainWindow(QMainWindow):
    key_switched = pyqtSignal(str)  # app.gemini_post ប្តូរ key (ពី thread ផ្សេង)

    def __init__(self):
        super().__init__()
        version = updater.local_version()
        self.setWindowTitle("Mr.Reach Dubber Ultimate" + (f"  v{version}" if version != "0" else ""))
        self.resize(*DESIGN_SIZE)
        self.setMinimumSize(900, 560)  # បើមិនកំណត់ layout បង្ខំទំហំអប្បបរមា ~1834px → បង្អួចធំជាងអេក្រង់តូចៗ ហើយបង្រួមមិនបាន
        self.settings = QSettings("KhmerTTS", "Studio")
        self.edge_voices = list(FALLBACK_EDGE_VOICES)
        self.cues = []
        self.last_result = None
        self.busy = False
        self.run_buttons = []
        self._workers = []
        self._job = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_job)

        self.tabs = QTabWidget()
        self.text_tab, self.srt_tab = self._build_text_tab(), self._build_srt_tab()
        self.tabs.addTab(self.text_tab, "✍️ អត្ថបទ")
        self.tabs.addTab(self.srt_tab, "🎬 SRT→វីដេអូ")
        self.overlay_tab = self._build_overlay_tab()  # បង្ហាញក្នុងទំព័រ 🏷 Logo & Ads (មិនមែន tab)
        self.brand_tab = self._build_brand_tab()
        self.tabs.addTab(self.brand_tab, "🎨 Logo ប៉ុណ្ណោះ")
        self.stt_tab, self.vsrt_tab = self._build_stt_tab(), self._build_vsrt_tab()
        self.merge_tab, self.batch_tab = self._build_merge_tab(), self._build_batch_tab()
        self.tabs.addTab(self.stt_tab, "🎧 សំឡេង→SRT")
        self.tabs.addTab(self.vsrt_tab, "📝 វីដេអូ→SRT")
        self.tabs.addTab(self.merge_tab, "🧩 Merge")
        self.tabs.addTab(self.batch_tab, "⚡ Auto")
        self.files_tab = self._build_files_tab()
        self.tabs.addTab(self.files_tab, "📁 ឯកសារ")
        self.tabs.currentChanged.connect(
            lambda i: self.refresh_files() if self.tabs.widget(i) is self.files_tab else None)
        self.tabs.currentChanged.connect(
            lambda i: self._brand_summary() if self.tabs.widget(i) is self.brand_tab else None)

        # 📂 Explorer ខាងឆ្វេង — ជ្រើសវីដេអូផ្ទាល់ (ចុចពីរដង / ➕ / អូសទម្លាក់)
        self.explorer = explorer_mod.ExplorerPanel(self.settings.value("explorer_dir", ""))
        self.explorer.use.connect(self._explorer_use)
        self.explorer.folder_changed.connect(lambda d: self.settings.setValue("explorer_dir", d))
        self.tabs.currentChanged.connect(lambda _: self._explorer_sync_target())
        self._drop_filter = _DropFilter(self)
        for i in range(self.tabs.count()):
            self._drop_filter.watch(self.tabs.widget(i))

        splitter = self.splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.explorer)
        splitter.addWidget(self.tabs)
        splitter.addWidget(self._build_voice_panel())
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 3)
        splitter.setStretchFactor(2, 2)
        splitter.setSizes([215, 860, 440])

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)
        lay.addWidget(self._build_header())
        # ✨ Simple mode — ផ្ទាំង Auto សាមញ្ញ (ប្តូរដោយប៊ូតុង ✨ Simple នៅខាងលើ)
        simple_ui.BOARD = False  # បន្ទះសៀគ្វី Vector (theme ចាស់) ត្រូវបានដកចេញ
        self.simple_page = simple_ui.SimplePage(self._scan_folder, self.settings)
        self.simple_page.start.connect(self._simple_start)
        self.simple_page.stop.connect(self._simple_stop)
        self.simple_page.btn_open.clicked.connect(lambda: open_path(OUTPUT_DIR))
        self.logo_page = logo_page_mod.LogoPage(self)
        self.simple_page.nav.connect(lambda: self._go_page(self.logo_page))
        self.stack = QStackedWidget()
        self.stack.addWidget(splitter)  # ប្លង់ចាស់ (មិនបង្ហាញទៀតទេ — រក្សាការកំណត់ដែលទំព័រថ្មីប្រើ)
        self.stack.addWidget(self.simple_page)
        self.stack.addWidget(self.logo_page)
        # 🎬 Dub Studio — ទំព័រកែសម្រួល (វីដេអូ · Dialogue · Timeline) · ទំព័រដើមក្នុងប្លង់ Studio
        self.studio_page = studio_mod.StudioPage(self, backend, OUTPUT_DIR)
        self.stack.addWidget(self.studio_page)
        # 🧭 Studio shell — របារមុខងារខាងឆ្វេង (ក្រុម) → គ្រប់មុខងារក្នុងមួយចុច · Classic = លាក់ (ទំព័រ Auto តែមួយ)
        self.nav = shell.SideNav(self)
        self.nav.selected.connect(self._nav_go)
        body = QHBoxLayout()
        body.setSpacing(10)
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        lay.addLayout(body, 1)
        self.stack.currentChanged.connect(lambda _: self._sync_nav())
        self.tabs.currentChanged.connect(lambda _: self._sync_nav())
        self.status_box = QWidget()
        status_lay = self._build_status_bar()
        status_lay.setContentsMargins(0, 0, 0, 0)
        self.status_box.setLayout(status_lay)
        lay.addWidget(self.status_box)
        # CPU · RAM · GPU · សីតុណ្ហភាព + AI/Encode ប្រើ GPU ឬ CPU
        self.sysbar = sysmon.SysBar()
        self.sysbar.gpu_fix.connect(self._gpu_fix)
        self.sysbar.driver_fix.connect(lambda: QDesktopServices.openUrl(QUrl("https://www.nvidia.com/Download/index.aspx")))
        lay.addWidget(self.sysbar)
        self._dev_timer = QTimer(self)
        self._dev_timer.timeout.connect(self._poll_device)
        self._dev_timer.start(1000)
        self.setCentralWidget(central)

        self._load_settings()
        explorer_on = self.settings.value("explorer_on", "true") in (True, "true")
        self.btn_explorer.setChecked(explorer_on)
        self.explorer.setVisible(explorer_on)  # (isVisible() = False មុនបង្អួចបង្ហាញ — ប្រើតម្លៃផ្ទាល់)
        self._explorer_sync_target()
        self._simple_load()
        self._apply_layout(self.settings.value("ui_layout", "studio"))
        self._hud_decorate()
        if self.layout_mode == "studio":  # បើកកម្មវិធី → Dub Studio
            self.stack.setCurrentWidget(self.studio_page)
            self._sync_nav()
        self._update_engine()
        self.load_edge_voices()
        if ffmpeg_setup.available():
            threading.Thread(target=overlay.pick_encoder, daemon=True).start()  # រក GPU encoder ជាមុន
        QTimer.singleShot(2000, self._check_revoked)
        QTimer.singleShot(1200, self._first_run)  # កុំព្យូទ័រថ្មី → ពិនិត្យ/ដំឡើងអ្វីៗដែលខ្វះ (ម្តងគត់)
        QTimer.singleShot(1000, self._fix_edge_version)
        QTimer.singleShot(3000, lambda: self.check_update(silent=True))  # ពិនិត្យ Update ស្ងាត់ៗ
        self._update_timer = QTimer(self)  # បើកកម្មវិធីយូរ → ពិនិត្យរៀងរាល់ 1 ម៉ោង
        self._update_timer.timeout.connect(lambda: self.check_update(silent=True))
        self._update_timer.start(60 * 60 * 1000)

    # ================= UI: voice settings (right) =================
    def _build_voice_panel(self):
        panel = QWidget()
        lay = QVBoxLayout(panel)

        engine_box = QGroupBox("⚙️ Engine")
        el = QHBoxLayout(engine_box)
        self.rb_edge = QRadioButton("Edge TTS (ឥតគិតថ្លៃ)")
        self.rb_gemini = QRadioButton("Gemini TTS")
        self.rb_edge.setChecked(True)
        self.engine_group = QButtonGroup(self)
        for rb in (self.rb_edge, self.rb_gemini):
            self.engine_group.addButton(rb)
            el.addWidget(rb)
            rb.toggled.connect(self._update_engine)
        lay.addWidget(engine_box)

        # Edge
        self.edge_box = QGroupBox("Edge TTS")
        ef = QFormLayout(self.edge_box)
        self.edge_lang = QComboBox()
        self.edge_voice = QComboBox()
        self.edge_lang.currentIndexChanged.connect(self._fill_edge_voices)
        ef.addRow("ភាសា", self.edge_lang)
        ef.addRow("សំឡេង", self.edge_voice)
        self.rate = self._slider(-50, 100, "%")
        self.pitch = self._slider(-50, 50, "Hz")
        self.volume = self._slider(-50, 50, "%")
        ef.addRow("ល្បឿន", self.rate[0])
        ef.addRow("Pitch", self.pitch[0])
        ef.addRow("Volume", self.volume[0])
        lay.addWidget(self.edge_box)

        # Gemini
        self.gemini_box = QGroupBox("Gemini TTS")
        gf = QFormLayout(self.gemini_box)
        self.gemini_model = QComboBox()
        self.gemini_model.addItems(backend.GEMINI_MODELS)
        self.gemini_voice = QComboBox()
        for v in backend.GEMINI_VOICES:
            self.gemini_voice.addItem(f"{v['name']} ({GENDER_KM[v['gender'].lower()]})", v["name"])
        self.gemini_style = QLineEdit()
        self.gemini_style.setPlaceholderText("ឧ. Read warmly and slowly, like a storyteller")
        gf.addRow("Model", self.gemini_model)
        gf.addRow("សំឡេង", self.gemini_voice)
        gf.addRow("រចនាប័ទ្ម", self.gemini_style)
        lay.addWidget(self.gemini_box)

        # Auto gender
        gender_box = QGroupBox("👩 👨 សំឡេងស្រី/ប្រុស")
        gl = QFormLayout(gender_box)
        self.auto_gender = QCheckBox("ជ្រើសដោយស្វ័យប្រវត្តិតាម (ស្រី)/(ប្រុស)")
        self.auto_gender.setChecked(True)
        self.voice_female = QComboBox()
        self.voice_male = QComboBox()
        self.auto_gender.toggled.connect(lambda on: (self.voice_female.setEnabled(on), self.voice_male.setEnabled(on)))
        gl.addRow(self.auto_gender)
        gl.addRow("សំឡេងស្រី", self.voice_female)
        gl.addRow("សំឡេងប្រុស", self.voice_male)
        # ចងចាំសំឡេងដែលបានជ្រើសភ្លាមៗ (ដាច់ដោយឡែកសម្រាប់ Edge និង Gemini)
        for gender, combo in (("female", self.voice_female), ("male", self.voice_male)):
            combo.currentIndexChanged.connect(
                lambda _, g=gender, c=combo: c.currentData() and self.settings.setValue(
                    f"voice_{g}_{self.engine()}", c.currentData()))
        self.edge_voice.currentIndexChanged.connect(
            lambda _: self.edge_voice.currentData() and self.settings.setValue("edge_voice", self.edge_voice.currentData()))
        lay.addWidget(gender_box)

        # Gemini key (TTS + សំឡេង → SRT)
        key_box = QGroupBox("🔑 Gemini / Bayon API Key")
        kv = QVBoxLayout(key_box)
        kl = QHBoxLayout()
        kv.addLayout(kl)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("ប្រើ GEMINI_API_KEY" if os.environ.get("GEMINI_API_KEY") else "AIza... (Gemini) ឬ bayon_sk_... (Bayon)")
        self.api_key.setToolTip("ដាក់ key ច្រើនបាន (បំបែកដោយ ,) — key មានបញ្ហា → ប្តូរទៅ key បន្ទាប់ដោយស្វ័យប្រវត្តិ")
        show = QPushButton("👁")
        show.setFixedWidth(40)
        show.setStyleSheet("padding:0")
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.api_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        more = QPushButton("➕")
        more.setFixedWidth(40)
        more.setStyleSheet("padding:0")
        more.setToolTip("បន្ថែម / គ្រប់គ្រង key ច្រើន (key បម្រុង)")
        more.clicked.connect(self._edit_keys)
        kl.addWidget(self.api_key)
        kl.addWidget(show)
        kl.addWidget(more)
        self.key_info = QLabel()
        self.key_info.setObjectName("hint")
        self.key_info.setWordWrap(True)
        self.key_info.setVisible(False)
        kv.addWidget(self.key_info)
        self.api_key.textChanged.connect(lambda _: self._key_info_refresh())
        self.key_switched.connect(lambda msg: (self._log(msg), self._key_info_refresh()))
        backend.key_switch_hook = self.key_switched.emit
        lay.addWidget(key_box)
        key_box.hide()  # key នៅក្នុង window "🔑 API Key (Admin)" ដាច់ដោយឡែក

        self.strip_parens = QCheckBox("លុបអត្ថបទក្នុង ( ) — ឈ្មោះតួអង្គ")
        self.strip_parens.setChecked(True)
        lay.addWidget(self.strip_parens)
        lay.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        scroll.setMinimumWidth(430)  # Kantumruy Pro ធំជាង Khmer UI
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        return scroll

    def _slider(self, lo, hi, unit):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        label = QLabel(f"0{unit}")
        label.setMinimumWidth(52)
        s.valueChanged.connect(lambda v: label.setText(f"{v:+d}{unit}"))
        h.addWidget(s)
        h.addWidget(label)
        return w, s

    # ================= UI: tabs =================
    def _run_button(self, text, fn):
        b = QPushButton(text)
        b.setObjectName("primary")
        b.setMinimumHeight(44)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(fn)
        self.run_buttons.append(b)
        return b

    def _file_row(self, placeholder, dialog_filter, on_pick=None, save=False):
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        btn = QPushButton("ជ្រើស...")

        def pick():
            if save:
                path, _ = QFileDialog.getSaveFileName(self, placeholder, edit.text() or OUTPUT_DIR, dialog_filter)
            else:
                path, _ = QFileDialog.getOpenFileName(self, placeholder, os.path.dirname(edit.text()), dialog_filter)
            if path:
                edit.setText(path)
                if on_pick:
                    on_pick(path)
        btn.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(btn)
        return edit, row

    def _build_text_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("បញ្ចូលអត្ថបទរឿងនៅទីនេះ...")
        self.text_count = QLabel("0 តួអក្សរ")
        self.text_edit.textChanged.connect(
            lambda: self.text_count.setText(f"{len(self.text_edit.toPlainText())} តួអក្សរ"))
        lay.addWidget(self.text_edit, 1)
        row = QHBoxLayout()
        row.addWidget(self._run_button("🔊 បង្កើតសំឡេង", self.run_text))
        row.addStretch()
        row.addWidget(self.text_count)
        lay.addLayout(row)
        return w

    def _build_srt_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.srt_path, srt_row = self._file_row("ឯកសារ .srt", "SRT (*.srt);;ឯកសារទាំងអស់ (*)", self.load_srt_file)
        form.addRow("SRT", srt_row)
        self.video_path, video_row = self._file_row("វីដេអូ (ជាជម្រើស) — ដាក់សំឡេងចូល ហើយកាត់ជាផ្នែកៗ",
                                                    VIDEO_FILTER)
        clear_video = QPushButton("✕")
        clear_video.setFixedWidth(36)
        clear_video.setStyleSheet("padding:0")
        clear_video.clicked.connect(self.video_path.clear)
        video_row.addWidget(clear_video)
        form.addRow("វីដេអូ", video_row)
        lay.addLayout(form)

        # ---- ដាក់ច្រើនឯកសារ (.srt + វីដេអូ) → ធ្វើម្តងមួយៗ ----
        qbar = QHBoxLayout()
        for text, fn in [("📚 ដាក់ច្រើន (.srt + វីដេអូ)", self._srtq_add_files),
                         ("📂 ពី Folder", self._srtq_add_folder)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            qbar.addWidget(b)
        self.srtq_tools = []
        for text, fn in [("✕ លុប", self._srtq_remove), ("សម្អាត", self._srtq_clear)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            qbar.addWidget(b)
            self.srtq_tools.append(b)
        self.srtq_summary = QLabel("ផ្គូផ្គងតាមឈ្មោះ: EP01.srt ↔ EP01.mp4")
        self.srtq_summary.setProperty("role", "muted")
        qbar.addWidget(self.srtq_summary)
        qbar.addStretch()
        lay.addLayout(qbar)
        self.srtq_rows, self.srtq_queue, self.srtq_cur = [], [], None
        self.srtq_active = False
        t = self.srtq_table = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["", "SRT", "វីដេអូ", "ស្ថានភាព"])
        hdr = t.horizontalHeader()
        for col, rmode in [(0, QHeaderView.ResizeToContents), (1, QHeaderView.Stretch),
                           (2, QHeaderView.Stretch), (3, QHeaderView.Stretch)]:
            hdr.setSectionResizeMode(col, rmode)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(30)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setMaximumHeight(190)
        t.cellDoubleClicked.connect(self._srtq_open)
        lay.addWidget(t)

        self.cue_info = QLabel("ចុចពីរដងលើ 'ភេទ' ដើម្បីប្តូរ · អាចកែអត្ថបទក្នុងតារាងបាន")
        self.cue_info.setProperty("role", "muted")
        lay.addWidget(self.cue_info)
        self.cue_table = QTableWidget(0, 5)
        self.cue_table.setHorizontalHeaderLabels(["#", "ពេល", "ភេទ", "អត្ថបទ", "ភាសាដើម"])
        hdr = self.cue_table.horizontalHeader()
        for col, mode in [(0, QHeaderView.ResizeToContents), (1, QHeaderView.ResizeToContents),
                          (2, QHeaderView.ResizeToContents), (3, QHeaderView.Stretch), (4, QHeaderView.Stretch)]:
            hdr.setSectionResizeMode(col, mode)
        self.cue_table.verticalHeader().setVisible(False)
        self.cue_table.setAlternatingRowColors(True)
        self.cue_table.setShowGrid(False)
        self.cue_table.itemChanged.connect(self._cue_edited)
        self.cue_table.cellDoubleClicked.connect(self._cycle_gender)
        self.cue_table.setMinimumHeight(150)
        lay.addWidget(self.cue_table, 1)

        opts = QGroupBox("🎛 ការកំណត់")
        g = QFormLayout(opts)
        self.fit = QCheckBox("ពន្លឿនសំឡេងឱ្យត្រូវនឹងពេល")
        self.fit.setChecked(True)
        self.max_speed = QDoubleSpinBox()
        self.max_speed.setRange(1.0, 2.5)
        self.max_speed.setSingleStep(0.1)
        self.max_speed.setValue(1.5)
        self.max_speed.setSuffix(" x")
        self.workers = QSpinBox()
        self.workers.setRange(1, 64)
        self.workers.setValue(32)
        self.workers.setToolTip("ចំនួនបន្ទាត់ដែលបង្កើតសំឡេងក្នុងពេលតែមួយ — ច្រើន = លឿន "
                                "(Edge: 32–48 ល្អ · Gemini: ប្រើត្រឹម 16)")
        self.audio_format = QComboBox()
        self.audio_format.addItems(["mp3", "wav"])
        row1 = QHBoxLayout()
        for widget in (self.fit, QLabel("ល្បឿនអតិបរមា"), self.max_speed, QLabel("ដំណើរការស្របគ្នា"),
                       self.workers, QLabel("ទម្រង់សំឡេង"), self.audio_format):
            row1.addWidget(widget)
        row1.addStretch()
        g.addRow(row1)

        self.orig_volume = QSpinBox()
        self.orig_volume.setRange(0, 100)
        self.orig_volume.setValue(15)
        self.orig_volume.setSuffix(" %")
        self.orig_mute = QCheckBox("🔇 Mute សំឡេងដើម (ឮតែសំឡេង TTS)")
        self.orig_novocal = QCheckBox("🎤 លុបតែការនិយាយ (រក្សាភ្លេង & សូរ)")
        self.orig_novocal.setToolTip("លុបសំឡេងនិយាយដើម (ឧ. ភាសាចិន) ចេញ ហើយរក្សាភ្លេង និងសូរផ្សេងៗ ដាក់ជាមួយសំឡេងខ្មែរ\n"
                                     "Demucs (AI) — GPU ប្រហែល 3–4 វិនាទី ក្នុងសំឡេង 1 នាទី · ដំឡើងម្តង (~100 MB)")
        self.orig_mute.toggled.connect(lambda on: self._sync_orig_controls())
        self.orig_novocal.toggled.connect(lambda on: self._sync_orig_controls())
        self.orig_duck = QComboBox()
        self.orig_duck.addItems(video_dub.DUCK_LABELS)
        self.orig_duck.setCurrentIndex(2)
        self.orig_duck.setToolTip("ចាប់សំឡេងនិយាយ (TTS) → បន្ថយភ្លេង/សំឡេងដើមដោយស្វ័យប្រវត្តិពេលកំពុងនិយាយ\n"
                                  "ហើយឡើងវិញពេលស្ងាត់ (ducking) — សំឡេងខ្មែរច្បាស់ ភ្លេងមិនគ្របពេក")
        self.orig_mute.setChecked(True)
        self.part_minutes = QSpinBox()
        self.part_minutes.setRange(0, 120)
        self.part_minutes.setValue(10)
        self.part_minutes.setSuffix(" នាទី")
        self.part_minutes.setSpecialValueText("មិនកាត់")
        row2 = QHBoxLayout()
        for widget in (QLabel("វីដេអូ — សំឡេងដើម"), self.orig_volume, self.orig_mute, self.orig_novocal,
                       QLabel("🔉 បន្ថយភ្លេងពេលនិយាយ"), self.orig_duck, QLabel("កាត់ជាផ្នែក"), self.part_minutes):
            row2.addWidget(widget)
        row2.addStretch()
        g.addRow(row2)
        lay.addWidget(opts)

        self.keep_full = QCheckBox("🎞 រក្សាទុកវីដេអូពេញផង")
        self.keep_full.setToolTip("ពេលកាត់ជាផ្នែក — រក្សាទុកវីដេអូទាំងមូលដែលដាក់សំឡេងបកប្រែរួច "
                                  "ជា <ឈ្មោះ>_full.mp4 ក្នុងថត Output (គ្មាន Ads, មិន encode បន្ថែម)")
        self.part_minutes.valueChanged.connect(lambda v: self.keep_full.setEnabled(v > 0))
        row = QHBoxLayout()
        self.btn_srt_run = self._run_button("🔊 បង្កើតសំឡេង / ដាក់ចូលវីដេអូ", self.run_srt)
        row.addWidget(self.btn_srt_run)
        self.btn_srtq_stop = QPushButton("■ បញ្ឈប់បន្ទាប់ពីឯកសារនេះ")
        self.btn_srtq_stop.clicked.connect(self._srtq_request_stop)
        self.btn_srtq_stop.hide()
        row.addWidget(self.btn_srtq_stop)
        save = QPushButton("💾 រក្សាទុក SRT ដែលបានកែ")
        save.clicked.connect(self.save_srt)
        row.addWidget(save)
        row.addWidget(self.keep_full)
        row.addStretch()
        lay.addLayout(row)
        self._srtq_render()
        return w

    def _build_stt_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.stt_path, stt_row = self._file_row("ឯកសារសំឡេង ឬវីដេអូ (ភាសាបរទេស)", MEDIA_FILTER)
        form.addRow("ឯកសារ", stt_row)
        self.stt_model = QComboBox()
        self.stt_model.addItems(transcribe.MODELS)
        form.addRow("Model", self.stt_model)
        self.stt_target = QComboBox()
        for code, label in [("km", "ភាសាខ្មែរ"), ("", "មិនបកប្រែ (រក្សាភាសាដើម)"), ("en", "English"),
                            ("th", "ថៃ"), ("vi", "វៀតណាម"), ("zh", "ចិន")]:
            self.stt_target.addItem(label, code)
        form.addRow("បកប្រែទៅជា", self.stt_target)
        self.stt_gender = QCheckBox("ចាប់ភេទអ្នកនិយាយ (ស្រី/ប្រុស)")
        self.stt_gender.setChecked(True)
        form.addRow(self.stt_gender)
        self.stt_dub = QCheckBox("បង្កើតសំឡេង TTS ភ្លាមបន្ទាប់ពីបាន SRT (ប្រើការកំណត់សំឡេងខាងស្តាំ)")
        self.stt_dub.setChecked(True)
        form.addRow(self.stt_dub)
        self.stt_video = QCheckBox("បើជាវីដេអូ — ដាក់សំឡេងខ្មែរចូលវីដេអូ ហើយកាត់ជាផ្នែកៗ (តាមការកំណត់ក្នុងផ្ទាំង SRT)")
        self.stt_video.setChecked(True)
        form.addRow(self.stt_video)
        lay.addLayout(form)
        note = QLabel("Gemini ស្តាប់ បកប្រែ និងចាប់ភេទក្នុងពេលតែមួយ។ សំឡេងវែងត្រូវបំបែកជាផ្នែក 5 នាទី (ផ្ញើស្របគ្នា)។\n"
                      "ឯកសារដើមរបស់អ្នកមិនត្រូវបានកែប្រែ ឬលុបទេ។")
        note.setProperty("role", "muted")
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(self._run_button("🎧 បម្លែងទៅជា SRT", self.run_stt))
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return w

    def _build_vsrt_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        intro = QLabel("Folder នីមួយៗ = រឿងមួយ (វីដេអូ Part) → Merge → បង្កើត .srt មួយ ហើយទុកក្នុង Folder នោះ · "
                       "មិនបង្កើតសំឡេង មិនកែវីដេអូ")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        buttons = QHBoxLayout()
        for text, fn in [("➕ បន្ថែម Folder", self._vsrt_add_folder),
                         ("➕ Folder មេ (Folder រងទាំងអស់)", self._vsrt_add_parent),
                         ("➕ វីដេអូ", self._vsrt_add_videos),
                         ("✕ លុប", self._vsrt_remove), ("សម្អាត", self._vsrt_clear)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        buttons.addStretch()
        lay.addLayout(buttons)
        self.vsrt_rows = []
        t = self.vsrt_table = QTableWidget(0, 5)
        t.setHorizontalHeaderLabels(["", "រឿង (Folder)", "វីដេអូ", "SRT ដែលនឹងបង្កើត", "ស្ថានភាព"])
        hdr = t.horizontalHeader()
        for col, rmode in [(0, QHeaderView.ResizeToContents), (1, QHeaderView.Stretch),
                           (2, QHeaderView.ResizeToContents), (3, QHeaderView.Stretch), (4, QHeaderView.Stretch)]:
            hdr.setSectionResizeMode(col, rmode)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(34)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setMinimumHeight(150)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(t, 1)

        form = QFormLayout()
        self.vsrt_mode = QComboBox()
        for key, label in [("auto", "🤖 Auto — subtitle ស្រាប់ក្នុងវីដេអូ បើគ្មាន → Whisper (ឥតគិតថ្លៃ)"),
                           ("sensevoice", "⚡ SenseVoice — លឿនបំផុត · ចិន/អង់គ្លេស/ជប៉ុន/កូរ៉េ (ឥតគិតថ្លៃ)"),
                           ("paraformer", "🎯 Paraformer-zh + VAD — ចិន ពាក្យត្រឹមត្រូវ ពេលវេលាល្អ (ឥតគិតថ្លៃ)"),
                           ("whisper", "🎙 Whisper — ស្តាប់លើកុំព្យូទ័រ (ឥតគិតថ្លៃ, គ្មាន API Key)"),
                           ("embedded", "📄 ទាញ subtitle ដែលមានស្រាប់ក្នុងវីដេអូ (លឿនបំផុត)"),
                           ("gemini", "✨ Gemini — បកប្រែ + ចាប់ភេទស្រី/ប្រុស (ត្រូវការ API Key)")]:
            self.vsrt_mode.addItem(label, key)
        form.addRow("វិធី", self.vsrt_mode)

        # Whisper: model + ភាសាដើម + GPU
        self.vsrt_wbox = QWidget()
        self.vsrt_wmodel = QComboBox()
        for key, label, mb in whisper_mod.MODELS:
            self.vsrt_wmodel.addItem(f"{label} (~{mb / 1000:.1f} GB)", key)
        self.vsrt_wmodel.setToolTip("model ទាញយកតែម្តងពេលប្រើលើកដំបូង · turbo / large ត្រូវការ GPU ទើបលឿន")
        self.vsrt_wlang = QComboBox()
        for code, label in whisper_mod.LANGUAGES:
            self.vsrt_wlang.addItem(label, code)
        self.vsrt_wlang.setToolTip("ភាសាដែលនិយាយក្នុងវីដេអូ — ជ្រើសឱ្យត្រូវ ល្អជាងរកឃើញខ្លួនឯង")
        self.vsrt_gpu = QLabel("…")
        self.btn_vsrt_gpu = QPushButton("⚡ បើក GPU (~1.5 GB)")
        self.btn_vsrt_gpu.setToolTip("ដំឡើង NVIDIA CUDA library (ម្តងគត់) — Whisper លឿនជាង CPU 10–30 ដង")
        self.btn_vsrt_gpu.clicked.connect(self._vsrt_install_gpu)
        self.btn_vsrt_gpu.hide()
        self.vsrt_wmodel_label = QLabel("Model")
        wrow = self._hrow(self.vsrt_wmodel_label, self.vsrt_wmodel, QLabel("ភាសាដើម"), self.vsrt_wlang,
                          self.vsrt_gpu, self.btn_vsrt_gpu)
        wrow.setContentsMargins(0, 0, 0, 0)
        # បកប្រែ SRT បន្ទាប់ពីស្តាប់ (Gemini / Bayon key) — ស្តាប់លើកុំព្យូទ័រ លឿន + បកប្រែតែអត្ថបទ (ថោក)
        self.vsrt_trans = QComboBox()
        for code, label in [("", "មិនបកប្រែ (ភាសាដើម)"), ("km", "→ ខ្មែរ (+ SRT ភាសាដើម)"), ("en", "→ English"),
                            ("th", "→ ថៃ"), ("vi", "→ វៀតណាម")]:
            self.vsrt_trans.addItem(label, code)
        self.vsrt_trans.setToolTip("បកប្រែអត្ថបទ SRT ដោយ Gemini ឬ Bayon key (ខាងស្តាំ) — "
                                   "SRT ភាសាដើមរក្សាទុកក្នុង SRT_ភាសាដើម")
        self.vsrt_trans_model = QComboBox()
        self.vsrt_trans_model.addItems(transcribe.MODELS)
        wbox_lay = QVBoxLayout()
        wbox_lay.setContentsMargins(0, 0, 0, 0)
        wbox_lay.addLayout(wrow)
        wbox_lay.addLayout(self._hrow(QLabel("បកប្រែ"), self.vsrt_trans, QLabel("Model"), self.vsrt_trans_model))
        self.vsrt_trans.currentIndexChanged.connect(
            lambda _: self.vsrt_trans_model.setEnabled(bool(self.vsrt_trans.currentData())))
        self.vsrt_trans_model.setEnabled(False)
        self.vsrt_wbox.setLayout(wbox_lay)
        form.addRow(self.vsrt_wbox)

        # Gemini: ភាសា SRT + model + ភេទ
        self.vsrt_gbox = QWidget()
        self.vsrt_target = QComboBox()
        for code, label in [("km", "ភាសាខ្មែរ (+ SRT ភាសាដើម)"), ("", "ភាសាដើមប៉ុណ្ណោះ (មិនបកប្រែ)"),
                            ("en", "English"), ("th", "ថៃ"), ("vi", "វៀតណាម"), ("zh", "ចិន")]:
            self.vsrt_target.addItem(label, code)
        self.vsrt_model = QComboBox()
        self.vsrt_model.addItems(transcribe.MODELS)
        self.vsrt_gender = QCheckBox("សម្គាល់ភេទ (ស្រី)/(ប្រុស) — សម្រាប់ Dub (បិទ = subtitle ស្អាតសម្រាប់មើល)")
        self.vsrt_gender.setChecked(True)
        grow = QVBoxLayout()
        grow.setContentsMargins(0, 0, 0, 0)
        grow.addLayout(self._hrow(QLabel("ភាសា SRT"), self.vsrt_target, QLabel("Model"), self.vsrt_model))
        grow.addWidget(self.vsrt_gender)
        self.vsrt_gbox.setLayout(grow)
        form.addRow(self.vsrt_gbox)
        self.vsrt_mode.currentIndexChanged.connect(lambda _: self._vsrt_mode_changed())
        self.vsrt_beside = QRadioButton("ក្នុង Folder រឿង (ផ្ទាំង ⚡ Auto ស្គាល់ភ្លាម)")
        self.vsrt_outdir = QRadioButton("ថត Output")
        self.vsrt_beside.setChecked(True)
        group = QButtonGroup(w)
        group.addButton(self.vsrt_beside)
        group.addButton(self.vsrt_outdir)
        form.addRow("រក្សាទុក", self._hrow(self.vsrt_beside, self.vsrt_outdir))
        lay.addLayout(form)
        self.vsrt_note = QLabel()
        self.vsrt_note.setProperty("role", "muted")
        self.vsrt_note.setWordWrap(True)
        lay.addWidget(self.vsrt_note)

        row = QHBoxLayout()
        row.addWidget(self._run_button("📝 បង្កើត SRT", self.run_vsrt))
        self.btn_vsrt_stop = QPushButton("■ បញ្ឈប់បន្ទាប់ពីរឿងនេះ")
        self.btn_vsrt_stop.setEnabled(False)
        self.btn_vsrt_stop.clicked.connect(self._vsrt_request_stop)
        row.addWidget(self.btn_vsrt_stop)
        row.addStretch()
        lay.addLayout(row)
        self.vsrt_active, self.vsrt_queue, self.vsrt_tmp, self.vsrt_cur = False, [], None, None
        self.vsrt_has_nvidia, self.vsrt_gpu_ok = False, False
        self._vsrt_mode_changed()
        self._vsrt_gpu_refresh()
        return w

    VSRT_NOTES = {
        "auto": "Part មាន subtitle ក្នុងខ្លួន (.mkv ច្រើនតែមាន) → ទាញ ហើយភ្ជាប់ភ្លាម · គ្មាន → Merge → Whisper ស្តាប់ "
                "· Folder រឿងA → រឿងA.srt (ភាសាដើម) ក្នុង Folder នោះ",
        "whisper": "Whisper ស្តាប់សំឡេងលើកុំព្យូទ័រផ្ទាល់ — ឥតគិតថ្លៃ គ្មាន API Key · ដំឡើងម្តង (~100 MB) + model ពេលប្រើលើកដំបូង "
                   "· មិនបកប្រែ មិនចាប់ភេទ",
        "sensevoice": "SenseVoice (Alibaba) + fsmn-vad — លឿនបំផុត: GPU សំឡេង 4 នាទី ≈ 3វិ (Whisper ≈ 15វិ) · "
                      "ចិន អង់គ្លេស កាតាំង ជប៉ុន កូរ៉េ · model ផ្ទុកតែម្តងសម្រាប់គ្រប់រឿង · ដំឡើងម្តង + model ~1 GB",
        "paraformer": "Paraformer-zh + fsmn-vad + វណ្ណយុត្តិ (FunASR) — សម្រាប់រឿងចិន: មិនបាត់ពាក្យ ពេលវេលាតាមតួអក្សរ · "
                      "GPU សំឡេង 4 នាទី ≈ 5វិ · ដំឡើងម្តង + model ~1 GB",
        "embedded": "ទាញតែ subtitle ដែលមានស្រាប់ក្នុងឯកសារវីដេអូ (subtitle track) — 1–2 វិនាទី · "
                    "subtitle ដែលដុតជាប់លើរូបភាព ទាញមិនបានទេ",
        "gemini": "Merge → Gemini · Folder រឿងA → រឿងA.srt (ភាសាខ្មែរ) ក្នុង Folder នោះ, SRT ភាសាដើមក្នុង "
                  "SRT_ភាសាដើម · ត្រូវការ Gemini API Key (ខាងស្តាំ)",
    }

    def _vsrt_mode_changed(self):
        mode = self.vsrt_mode.currentData()
        fun, whisper_like = mode in ("sensevoice", "paraformer"), mode in ("auto", "whisper")
        self.vsrt_wbox.setVisible(fun or whisper_like)
        self.vsrt_wmodel_label.setVisible(whisper_like)
        self.vsrt_wmodel.setVisible(whisper_like)
        # GPU: Whisper ប្រើ CUDA library ពី pip · SenseVoice/Paraformer ប្រើ torch កំណែ CUDA
        ok = funasr_mod.gpu_ready() if fun else self.vsrt_gpu_ok
        who = "SenseVoice/Paraformer" if fun else "Whisper"
        self.vsrt_gpu.setText("⚡ GPU" if ok else "💻 CPU")
        self.vsrt_gpu.setToolTip(f"{who} ប្រើកាត NVIDIA — លឿន" if ok else f"{who} ប្រើ CPU")
        self.btn_vsrt_gpu.setText(f"⚡ បើក GPU (~{2.5 if fun else 1.5} GB)")
        self.btn_vsrt_gpu.setVisible(self.vsrt_has_nvidia and not ok and (not fun or funasr_mod.installed()))
        self.vsrt_gbox.setVisible(mode == "gemini")
        self.vsrt_note.setText(self.VSRT_NOTES[mode])

    def _vsrt_gpu_refresh(self):
        """ពិនិត្យ GPU នៅខាងក្រោយ (nvidia-smi អាចចំណាយពេលបន្តិច)"""
        def check():
            return whisper_mod.has_nvidia(), whisper_mod.gpu_ready()

        def show(result):
            self.vsrt_has_nvidia, self.vsrt_gpu_ok = result
            self._vsrt_mode_changed()  # ស្លាក/ប៊ូតុង GPU តាមវិធីដែលជ្រើស
            if not self.settings.contains("vsrt_wmodel"):  # លំនាំដើម: GPU → turbo, CPU → small
                self._select_data(self.vsrt_wmodel, "large-v3-turbo" if self.vsrt_gpu_ok else "small")
        self.vsrt_has_nvidia, self.vsrt_gpu_ok = False, False
        worker = Worker(check)
        worker.done.connect(show)
        self._start_worker(worker)

    def _vsrt_install_gpu(self):
        if self.busy:
            return
        if self.vsrt_mode.currentData() in ("sensevoice", "paraformer"):
            if QMessageBox.question(self, "បើក GPU សម្រាប់ SenseVoice / Paraformer",
                                    "ទាញយក PyTorch កំណែ NVIDIA CUDA (~2.5 GB, ម្តងគត់) ជំនួសកំណែ CPU។\n"
                                    "បន្ទាប់មក SenseVoice / Paraformer នឹងលឿនជាង CPU ច្រើនដង។\n\n"
                                    "ទាញយកឥឡូវនេះ?") != QMessageBox.Yes:
                return
            funasr_mod.stop_servers()  # process ចាស់កំពុងប្រើ torch CPU → បិទសិន (Windows ចាក់សោឯកសារ)
            return self._vsrt_pip(funasr_mod.gpu_packages(), "PyTorch CUDA (~2.5 GB)", self._vsrt_mode_changed)
        if QMessageBox.question(self, "បើក GPU សម្រាប់ Whisper",
                                "ទាញយក NVIDIA CUDA library (~1.5 GB, ម្តងគត់)។\n"
                                "បន្ទាប់មក Whisper នឹងលឿនជាង CPU ច្រើនដង។\n\nទាញយកឥឡូវនេះ?") != QMessageBox.Yes:
            return
        self._vsrt_pip(whisper_mod.GPU_PACKAGES, "NVIDIA CUDA (~1.5 GB)", self._vsrt_gpu_refresh)

    def _vsrt_pip(self, packages, label, then):
        """pip install នៅខាងក្រោយ — បង្ហាញបន្ទាត់ចុងក្រោយនៃ pip ក្នុងរបារស្ថានភាព"""
        last = {"line": ""}
        self.begin_stages(f"ដំឡើង {label}", [f"ដំឡើង {label}"])
        self.enter_stage(f"ដំឡើង {label}")
        poll = QTimer(self)

        def tick():
            if not self.busy:  # ចប់ ឬបរាជ័យ → ឈប់សរសេរជាន់សារ
                return poll.stop()
            self.set_status(f"កំពុងដំឡើង {label}... {last['line'][:90]}")
        poll.timeout.connect(tick)
        poll.start(500)

        def work():
            whisper_mod.pip_install(packages, lambda line: last.__setitem__("line", line))

        def done(_):
            poll.stop()
            self.set_result(None, f"✓ ដំឡើង {label} រួចរាល់")
            then()
        self.run_sync(work, f"កំពុងដំឡើង {label}...", done)

    def _build_merge_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("វីដេអូដែលត្រូវបញ្ចូលគ្នា — អូស ឬប្រើ ↑ ↓ ដើម្បីប្តូរលំដាប់"))
        self.merge_list = FileListBox("ជ្រើសវីដេអូ")
        lay.addWidget(self.merge_list, 1)
        self.merge_reencode = QCheckBox("Encode ឡើងវិញ (យឺត — ប្រើតែពេលលទ្ធផលមានបញ្ហា)")
        lay.addWidget(self.merge_reencode)
        note = QLabel("វីដេអូដែលមានទម្រង់ដូចគ្នាត្រូវចម្លងផ្ទាល់ — លឿនបំផុត ហើយគុណភាពមិនបាត់បង់។")
        note.setProperty("role", "muted")
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(self._run_button("🎬 Merge វីដេអូ", self.run_merge))
        row.addStretch()
        lay.addLayout(row)
        return w

    # ================= Logo / Lower third =================
    OV_POS = [("tl", "↖ លើ ឆ្វេង"), ("tc", "⬆ លើ កណ្តាល"), ("tr", "↗ លើ ស្តាំ"),
              ("bl", "↙ ក្រោម ឆ្វេង"), ("bc", "⬇ ក្រោម កណ្តាល"), ("br", "↘ ក្រោម ស្តាំ")]
    OV_KEY = [("auto", "✨ Auto (រកឃើញខ្លួនឯង)"), ("green", "🟩 Green screen"), ("blue", "🟦 Blue screen"),
              ("none", "គ្មាន (ប្រើដូចដើម)")]
    # (prefix, ចំណងជើង, លំនាំដើម)
    OV_DEFAULTS = {"lg": {"pos": "tr", "size": 12, "margin": 3, "opacity": 90, "strength": 15},
                   "lg2": {"pos": "tl", "size": 12, "margin": 3, "opacity": 90, "strength": 15},
                   "lt": {"pos": "bl", "size": 45, "margin": 4, "opacity": 100, "strength": 15,
                          "start": 10, "every": 5, "show": 8, "per_part": True}}

    def _build_overlay_tab(self):
        w = QWidget()
        outer = QHBoxLayout(w)
        left_w = QWidget()
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 6, 0)
        self.ov, self.ov_boxes = {}, {}
        self._ov_loading = False
        left.addWidget(self._preset_bar())
        left.addWidget(self._overlay_card("lg", "🏷 Logo", "Logo នៅជ្រុងវីដេអូ — បង្ហាញជានិច្ច (វីដេអូនឹង loop)"))
        left.addWidget(self._overlay_card("lg2", "🏷 Logo 2", "Logo ទី 2 (ឧ. ជ្រុងម្ខាងទៀត) — បង្ហាញជានិច្ច ជាមួយ Logo ទី 1"))
        left.addWidget(self._overlay_card("lt", "📺 Lower third", "ផ្ទាំងអក្សរខាងក្រោម — លេចឡើងតាមពេលកំណត់"))
        left.addWidget(self._watermark_card())
        left.addWidget(self._ads_card())
        self.ov_confirm = QCheckBox("👀 បង្ហាញ Preview ឱ្យចុច OK មុនពេលចាប់ផ្តើមដំណើរការ")
        self.ov_confirm.setChecked(True)
        left.addWidget(self.ov_confirm)
        note = QLabel("ប្រើ PNG ថ្លា, MP4 Greenscreen ឬ MOV/WEBM ថ្លា · អនុវត្តលើ SRT → វីដេអូ, សំឡេង → SRT និង Auto\n"
                      "⚠ ការដាក់ Logo ត្រូវ encode វីដេអូឡើងវិញ (ប្រើ GPU បើមាន)")
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        left.addWidget(note)
        left.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(left_w)
        self.ov_settings_panel = scroll  # ទំព័រ Logo & Ads: ក្នុងប៊ូតុង ⚙ ការកំណត់
        outer.addWidget(scroll, 3)

        self.ov_preview_panel = QWidget()  # ទំព័រ Logo & Ads: ផ្ទាំង Preview
        right = QVBoxLayout(self.ov_preview_panel)
        right.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        title = QLabel("👀 មើលជាមុន")
        title.setStyleSheet("font-weight:bold")
        head.addWidget(title)
        head.addStretch()
        self.ov_aspect = QComboBox()
        for key, label in [("auto", "📐 Auto (តាមវីដេអូ)"), ("16:9", "▭ 16:9 ដេក"), ("9:16", "▯ 9:16 បញ្ឈរ"),
                           ("1:1", "□ 1:1 ការ៉េ"), ("4:5", "4:5 Facebook/IG"), ("4:3", "4:3")]:
            self.ov_aspect.addItem(label, key)
        self.ov_aspect.setToolTip("Aspect ratio នៃផ្ទៃ Preview — Auto ប្រើទំហំវីដេអូពិត")
        self.ov_aspect.currentIndexChanged.connect(lambda _: self._ov_timer.start(50))
        head.addWidget(self.ov_aspect)
        refresh = QPushButton("↻")
        refresh.setToolTip("គូរឡើងវិញ")
        refresh.setFixedWidth(40)
        refresh.setStyleSheet("padding:0")
        refresh.clicked.connect(self._overlay_preview)
        head.addWidget(refresh)
        right.addLayout(head)
        self.ov_preview = QLabel("ជ្រើស Logo ឬ Lower third ដើម្បីមើលជាមុន")
        self.ov_preview.setObjectName("stageLabel")
        self.ov_preview.setAlignment(Qt.AlignCenter)
        self.ov_preview.setMinimumSize(280, 158)
        self.ov_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.ov_preview.setWordWrap(True)
        self.ov_preview.hide()  # ជំនួសដោយ ov_stage (លេងវីដេអូ + អូស Logo) — label ចាស់ទុកសម្រាប់សារកំហុស
        self.ov_stage = overlay_stage.OverlayStage(self)
        right.addWidget(self.ov_stage, 1)
        right.addWidget(self.ov_preview)
        self.btn_ov_clip = QPushButton("▶ Preview វីដេអូ (~10វិ)")
        self.btn_ov_clip.setCursor(Qt.PointingHandCursor)
        self.btn_ov_clip.clicked.connect(self._overlay_clip)
        right.addWidget(self.btn_ov_clip)
        self.ov_preview_note = QLabel("ចុចលើវីដេអូក្នុងបញ្ជីខាងឆ្វេង ដើម្បីមើល Preview · Lower third លេចនៅវិនាទីទី 1")
        self.ov_preview_note.setProperty("role", "muted")
        self.ov_preview_note.setWordWrap(True)
        right.addWidget(self.ov_preview_note)
        outer.addWidget(self.ov_preview_panel, 2)

        self._ov_pixmap = None
        self._ov_pending = False
        self._ov_timer = QTimer(self)
        self._ov_timer.setSingleShot(True)
        self._ov_timer.setInterval(450)
        self._ov_timer.timeout.connect(self._overlay_preview)
        self.video_path.textChanged.connect(lambda _: self._ov_timer.start())
        return w

    def _overlay_card(self, prefix, title, hint):
        d = self.OV_DEFAULTS[prefix]
        box = QGroupBox(title)
        form = QFormLayout(box)
        c = {}
        c["on"] = QCheckBox(hint)
        form.addRow(c["on"])
        c["path"], row = self._file_row("ជ្រើស PNG / MP4 Greenscreen / MOV ថ្លា", overlay.OVERLAY_FILTER)
        c["shrink"] = QPushButton("⚡ បង្រួម")
        c["shrink"].setToolTip("បង្រួមឯកសារឲ្យតូចត្រឹមទំហំដែលបង្ហាញពិតលើវីដេអូ (វីដេអូ Greenscreen → លុបពណ៌ជាមុន ក្លាយជាវីដេអូថ្លា)\n"
                               "→ ដាក់ Logo លឿនជាង 4–6 ដង ស៊ី CPU/RAM តិច · ឯកសារដើមមិនប៉ះពាល់ (បង្កើត <ឈ្មោះ>_small)")
        c["shrink"].clicked.connect(lambda _, p=prefix: self._shrink_overlay(p))
        row.addWidget(c["shrink"])
        form.addRow("ឯកសារ", row)
        c["info"] = QLabel()
        c["info"].setProperty("role", "muted")
        c["info"].setWordWrap(True)
        form.addRow("", c["info"])

        c["key"] = QComboBox()
        for key, label in self.OV_KEY:
            c["key"].addItem(label, key)
        c["strength"] = self._spin(1, 60, d["strength"], " %", "ភាពខ្លាំងនៃការលុបពណ៌ — បង្កើនបើនៅសល់ពណ៌បៃតង")
        form.addRow("លុបពណ៌", self._hrow(c["key"], QLabel("ខ្លាំង"), c["strength"]))

        c["pos"] = QComboBox()
        for key, label in self.OV_POS:
            c["pos"].addItem(label, key)
        self._select_data(c["pos"], d["pos"])
        c["size"] = self._spin(2, 400, d["size"], " %",
                               "ទំហំ ធៀបនឹងទទឹងវីដេអូ — លើស 100% = ធំជាងវីដេអូ (ផ្នែកលើសត្រូវកាត់ចោល)")
        form.addRow("ទីតាំង", self._hrow(c["pos"], QLabel("ទំហំ"), c["size"]))
        c["margin"] = self._spin(0, 30, d["margin"], " %", "គម្លាតពីគែមវីដេអូ")
        c["opacity"] = self._spin(5, 100, d["opacity"], " %", "ភាពមើលឃើញ (100% = មិនថ្លា)")
        form.addRow("គម្លាត", self._hrow(c["margin"], QLabel("ភាពច្បាស់"), c["opacity"]))
        c["x"] = self._dspin(-100, 100, 0, " %", "រំកិលទៅស្តាំ (+) ឬឆ្វេង (−) — % នៃទទឹងវីដេអូ")
        c["y"] = self._dspin(-100, 100, 0, " %", "រំកិលចុះក្រោម (+) ឬឡើងលើ (−) — % នៃកម្ពស់វីដេអូ")
        reset = QPushButton("↺")
        reset.setToolTip("កំណត់ X / Y ឡើងវិញ (0)")
        reset.setFixedWidth(36)
        reset.setStyleSheet("padding:0")
        reset.clicked.connect(lambda: (c["x"].setValue(0), c["y"].setValue(0)))
        form.addRow("សារ៉េ", self._hrow(QLabel("X"), c["x"], QLabel("Y"), c["y"], reset))

        if prefix == "lt":
            c["start"] = self._spin(0, 3600, d["start"], " វិ", "លេចឡើងលើកដំបូងនៅវិនាទីទី...")
            c["every"] = self._dspin(0, 120, d["every"], " នាទី",
                                     "លេចម្តងទៀតរៀងរាល់... (0 = តែម្តង · 0.5 = 30 វិនាទី)")
            c["every"].setSpecialValueText("តែម្តង")
            form.addRow("ចាប់ផ្តើម", self._hrow(c["start"], QLabel("ម្តងទៀតរៀងរាល់"), c["every"]))
            c["show"] = self._spin(1, 120, d["show"], " វិ", "រយៈពេលបង្ហាញ (សម្រាប់រូបភាព — វីដេអូលេងដល់ចប់)")
            c["per_part"] = QCheckBox("រាប់ពេលពីដើមផ្នែកនីមួយៗ")
            c["per_part"].setChecked(d["per_part"])
            c["per_part"].setToolTip("ពេលកាត់វីដេអូជាផ្នែក — ផ្នែកនីមួយៗមាន Lower third ដូចគ្នា")
            form.addRow("បង្ហាញ", self._hrow(c["show"], c["per_part"]))

        c["path"].textChanged.connect(lambda _, p=prefix: self._overlay_file_changed(p))
        for key, widget in c.items():
            if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.valueChanged.connect(lambda _: self._ov_timer.start())
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(lambda _: self._ov_timer.start())
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(lambda _: self._ov_timer.start())
        self.ov[prefix] = c
        self.ov_boxes[prefix] = box
        return box

    def _watermark_card(self):
        box = QGroupBox("💧 Watermark (ឈ្មោះលោតទៅមក)")
        form = QFormLayout(box)
        m = self.wm = {}
        m["on"] = QCheckBox("បង្ហាញឈ្មោះរបស់យើងរំកិលលើវីដេអូ (ការពារការលួចវីដេអូ)")
        form.addRow(m["on"])
        m["text"] = QLineEdit()
        m["text"].setPlaceholderText("ឧ. Mr.Reach Dubber Ultimate")
        form.addRow("អក្សរ", m["text"])
        m["font"] = QFontComboBox()
        m["font"].setCurrentFont(QFont("Kantumruy Pro"))
        m["font"].setToolTip("Font ទាំងអស់ដែលមានលើកុំព្យូទ័រនេះ")
        m["bold"] = QCheckBox("ដិត")
        m["bold"].setChecked(True)
        form.addRow("Font", self._hrow(m["font"], m["bold"]))
        m["color"] = QLineEdit("#ffffff")
        m["color"].setMaximumWidth(110)
        pick = QPushButton("🎨")
        pick.setFixedWidth(40)
        pick.setStyleSheet("padding:0")
        pick.setToolTip("ជ្រើសពណ៌")

        def choose_color():
            color = QColorDialog.getColor(QColor(m["color"].text()), self, "ពណ៌ Watermark")
            if color.isValid():
                m["color"].setText(color.name())
        pick.clicked.connect(choose_color)
        swatch = QLabel()
        swatch.setFixedSize(26, 26)
        m["color"].textChanged.connect(lambda c: swatch.setStyleSheet(
            f"background:{c if QColor(c).isValid() else '#000'}; border-radius:6px; border:1px solid #888"))
        m["color"].textChanged.emit(m["color"].text())
        m["outline"] = QCheckBox("គែមខ្មៅ")
        m["outline"].setChecked(True)
        form.addRow("ពណ៌", self._hrow(swatch, m["color"], pick, m["outline"]))
        m["size"] = self._spin(2, 100, 18, " %", "ទទឹងអក្សរ ធៀបនឹងទទឹងវីដេអូ")
        m["opacity"] = self._spin(5, 100, 45, " %", "ភាពច្បាស់ (តិច = ថ្លាជាង)")
        form.addRow("ទំហំ", self._hrow(m["size"], QLabel("ភាពច្បាស់"), m["opacity"]))
        m["motion"] = QComboBox()
        m["motion"].addItem("🏓 រំកិលទៅមក (Bounce)", "bounce")
        m["motion"].addItem("🔀 លោតទីតាំង", "jump")
        m["motion"].addItem("📌 នៅស្ងៀម (កំណត់ទីតាំង)", "static")
        m["speed"] = self._spin(1, 50, 6, " %/វិ", "ល្បឿនរំកិល — % នៃទទឹងវីដេអូក្នុងមួយវិនាទី")
        m["interval"] = self._spin(1, 120, 5, " វិ", "លោតទៅទីតាំងថ្មីរៀងរាល់...")
        rate = QLabel()
        form.addRow("ចលនា", self._hrow(m["motion"], rate, m["speed"], m["interval"]))

        # ទីតាំង: នៅស្ងៀម → ជ្រុង + X/Y · រំកិល → តំបន់ដែលអក្សររំកិល
        m["region"] = QComboBox()
        for key, label in [("full", "↕ ពេញវីដេអូ"), ("top", "⬆ ពាក់កណ្តាលលើ"), ("bottom", "⬇ ពាក់កណ្តាលក្រោម"),
                           ("middle", "↔ កណ្តាល")]:
            m["region"].addItem(label, key)
        m["region"].setToolTip("អក្សររំកិលតែក្នុងតំបន់នេះ — ឧ. ពាក់កណ្តាលលើ ដើម្បីកុំឱ្យបាំង subtitle")
        m["pos"] = QComboBox()
        for key, label in self.OV_POS:
            m["pos"].addItem(label, key)
        self._select_data(m["pos"], "tc")
        m["x"] = self._dspin(-100, 100, 0, " %", "រំកិលទៅស្តាំ (+) ឬឆ្វេង (−) — % នៃទទឹងវីដេអូ")
        m["y"] = self._dspin(-100, 100, 0, " %", "រំកិលចុះក្រោម (+) ឬឡើងលើ (−) — % នៃកម្ពស់វីដេអូ")
        reset = QPushButton("↺")
        reset.setToolTip("កំណត់ X / Y ឡើងវិញ (0)")
        reset.setFixedWidth(36)
        reset.setStyleSheet("padding:0")
        reset.clicked.connect(lambda: (m["x"].setValue(0), m["y"].setValue(0)))
        form.addRow("ទីតាំង", self._hrow(m["region"], m["pos"]))
        xy_box = QWidget()
        xy_row = self._hrow(QLabel("X"), m["x"], QLabel("Y"), m["y"], reset)
        xy_row.setContentsMargins(0, 0, 0, 0)
        xy_box.setLayout(xy_row)
        xy_label = QLabel("សារ៉េ")
        form.addRow(xy_label, xy_box)

        def motion_changed():
            motion = m["motion"].currentData()
            m["speed"].setVisible(motion == "bounce")
            m["interval"].setVisible(motion == "jump")
            rate.setVisible(motion != "static")
            rate.setText("ល្បឿន" if motion == "bounce" else "រៀងរាល់")
            m["region"].setVisible(motion != "static")
            for widget in (m["pos"], xy_label, xy_box):
                widget.setVisible(motion == "static")
        m["motion"].currentIndexChanged.connect(lambda _: motion_changed())
        motion_changed()

        for key, widget in m.items():
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(lambda _: self._ov_timer.start())
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.valueChanged.connect(lambda _: self._ov_timer.start())
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(lambda _: self._ov_timer.start())
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(lambda _: self._ov_timer.start())
        m["text"].textChanged.connect(
            lambda t: m["on"].setChecked(True) if t.strip() and not self._ov_loading else None)
        return box

    def watermark_spec(self):
        m = self.wm
        text = m["text"].text().strip()
        if not m["on"].isChecked() or not text:
            return None
        color = m["color"].text().strip()
        path = watermark.render(text, m["font"].currentFont().family(), m["bold"].isChecked(),
                                color if QColor(color).isValid() else "#ffffff", m["outline"].isChecked())
        spec = {"path": path, "label": text, "key": "none", "mode": "always", "size": m["size"].value(),
                "opacity": m["opacity"].value(), "watermark": True, "kind": "wm"}
        if m["motion"].currentData() == "static":  # ដូច Logo: ជ្រុង + គម្លាត + X/Y
            spec.update(pos=m["pos"].currentData(), margin=3, x=m["x"].value(), y=m["y"].value())
        else:
            spec.update(motion=m["motion"].currentData(), region=m["region"].currentData(),
                        speed=m["speed"].value(), interval=m["interval"].value())
        return spec

    def _ads_card(self):
        box = QGroupBox("📢 Ads (វីដេអូពាណិជ្ជកម្ម)")
        form = QFormLayout(box)
        a = self.ad = {}
        a["on"] = QCheckBox("សៀតវីដេអូ Ads ខ្លីចូលក្នុងវីដេអូ")
        form.addRow(a["on"])
        a["path"], row = self._file_row("ជ្រើសវីដេអូ Ads (.mp4, .mov ...)", VIDEO_FILTER)
        a["shrink"] = self._ad_shrink_button("path", "info")
        row.addWidget(a["shrink"])
        form.addRow("⏸ Ads កណ្តាល", row)
        a["info"] = QLabel()
        a["info"].setProperty("role", "muted")
        form.addRow("", a["info"])
        a["path_end"], row = self._file_row("ទុកទទេ = ប្រើវីដេអូដូច Ads កណ្តាល", VIDEO_FILTER)
        a["path_end"].setToolTip("វីដេអូ Ads ផ្សេងសម្រាប់ដាក់នៅចុង — ទុកទទេ ដើម្បីប្រើ Ads កណ្តាលដដែល")
        a["shrink_end"] = self._ad_shrink_button("path_end", "info_end")
        row.addWidget(a["shrink_end"])
        form.addRow("⏹ Ads ចុង", row)
        a["info_end"] = QLabel()
        a["info_end"].setProperty("role", "muted")
        form.addRow("", a["info_end"])
        a["mid"] = QCheckBox("⏸ កណ្តាល")
        a["mid"].setChecked(True)
        a["mid"].setToolTip("ដាក់នៅចន្លោះស្ងាត់រវាង subtitle ជិតកណ្តាល — មិនកាត់ពាក់កណ្តាលប្រយោគ")
        a["end"] = QCheckBox("⏹ ចុង")
        a["end"].setChecked(True)
        form.addRow("ដាក់នៅ", self._hrow(a["mid"], a["end"]))
        a["per_part"] = QCheckBox("ផ្នែកនីមួយៗ")
        a["per_part"].setChecked(True)
        a["per_part"].setToolTip("បើក: ផ្នែក 10 នាទីនីមួយៗមាន Ads នៅកណ្តាល និងចុងរបស់វា\n"
                                 "បិទ: តែកណ្តាល និងចុងនៃវីដេអូទាំងមូលប៉ុណ្ណោះ")
        a["volume"] = self._spin(0, 200, 100, " %", "កម្រិតសំឡេង Ads")
        form.addRow("ក្នុង", self._hrow(a["per_part"], QLabel("សំឡេង"), a["volume"]))
        note = QLabel("Ads ត្រូវប្តូរទំហំឱ្យត្រូវនឹងវីដេអូដោយស្វ័យប្រវត្តិ (របារខ្មៅបើរាងខុសគ្នា) · ផ្នែកខ្លីជាង 1 នាទីមិនដាក់ Ads កណ្តាល")
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        form.addRow(note)

        def file_changed(key, info_key):
            path = a[key].text().strip()
            if not path:
                return a[info_key].setText("" if key == "path" else "↳ ប្រើវីដេអូដូច Ads កណ្តាល")
            if not os.path.isfile(path):
                return a[info_key].setText("⚠ រកមិនឃើញឯកសារ")
            try:
                info = overlay.media_info(path)
                text = f"🎞 {info['width']}×{info['height']} · {info['duration']:.1f}s · {fmt_size(os.path.getsize(path))}"
                if ads_mod.needs_shrink(path):
                    text += "  ·  ⚡ ធំ — ចុច បង្រួម ឲ្យសៀតចូលលឿន"
                a[info_key].setText(text)
                if not a["on"].isChecked() and not self._ov_loading:
                    a["on"].setChecked(True)
            except Exception as e:  # noqa: BLE001
                a[info_key].setText("⚠ រកមិនឃើញ ffmpeg" if not ffmpeg_setup.available() else f"⚠ {e}")
        a["path"].textChanged.connect(lambda _: file_changed("path", "info"))
        a["path_end"].textChanged.connect(lambda _: file_changed("path_end", "info_end"))
        file_changed("path_end", "info_end")
        return box

    def ads_spec(self):
        """ការកំណត់ Ads (សម្រាប់ video_dub.mix_and_split) ឬ None"""
        a = self.ad
        spec = {"path": a["path"].text().strip(), "path_end": a["path_end"].text().strip(), "mid": a["mid"].isChecked(), "end": a["end"].isChecked(),
                "per_part": a["per_part"].isChecked(), "volume": a["volume"].value()}
        return spec if a["on"].isChecked() and ads_mod.active(spec) else None

    @staticmethod
    def _spin(lo, hi, value, suffix, tip):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(value)
        s.setSuffix(suffix)
        s.setToolTip(tip)
        return s

    @staticmethod
    def _dspin(lo, hi, value, suffix, tip):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(1)
        s.setSingleStep(0.5)
        s.setValue(value)
        s.setSuffix(suffix)
        s.setToolTip(tip + " · ចុច ↑ ↓ ឬ scroll ដើម្បីរំកិល")
        return s

    @staticmethod
    def _hrow(*widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch()
        return row

    def _overlay_file_changed(self, prefix):
        c = self.ov[prefix]
        path = c["path"].text().strip()
        if not path:
            c["info"].setText("")
        elif not os.path.isfile(path):
            c["info"].setText("⚠ រកមិនឃើញឯកសារ")
        else:
            try:
                text = f"{overlay.describe(path)} · {fmt_size(os.path.getsize(path))}"
                if overlay.needs_shrink(path, c["size"].value(), self._ref_width()):
                    text += "  ·  ⚡ ធំ — ចុច បង្រួម ឲ្យដាក់លឿន"
                elif overlay.is_small(path):
                    text += "  ·  ⚡ បង្រួមរួច"
                c["info"].setText(text)
                if not c["on"].isChecked() and not self._ov_loading:  # ទើបជ្រើសឯកសារ → បើកស្វ័យប្រវត្តិ
                    c["on"].setChecked(True)
            except Exception as e:  # noqa: BLE001
                c["info"].setText("⚠ រកមិនឃើញ ffmpeg" if not ffmpeg_setup.available() else f"⚠ {e}")
        self._ov_timer.start()

    def _ref_width(self):
        """ទទឹងវីដេអូដែលកំពុង Preview (សម្រាប់គណនាទំហំ Logo ពេលបង្រួម) · គ្មាន → Full HD"""
        video = self.video_path.text().strip()
        try:
            return (overlay.media_info(video)["width"] or overlay.REF_WIDTH) if os.path.isfile(video) else overlay.REF_WIDTH
        except Exception:  # noqa: BLE001
            return overlay.REF_WIDTH

    def _shrink_overlay(self, prefix):
        """⚡ បង្រួម Logo / Lower third នៅ background → ប្តូរឯកសារទៅ <ឈ្មោះ>_small, លុបពណ៌ = ស្វ័យប្រវត្តិ (លុបរួចហើយ)"""
        c = self.ov[prefix]
        path = c["path"].text().strip()
        if not os.path.isfile(path):
            c["info"].setText("⚠ ជ្រើសឯកសារសិន")
            return
        if not self._check_ffmpeg():
            return
        size, key, strength, ref_w = c["size"].value(), c["key"].currentData(), c["strength"].value() / 100, self._ref_width()
        btn = c["shrink"]
        btn.setEnabled(False)
        btn.setText("⏳ កំពុងបង្រួម...")

        def restore():
            btn.setEnabled(True)
            btn.setText("⚡ បង្រួម")

        def done(r):
            restore()
            self._select_data(c["key"], "auto")  # ពណ៌លុបរួចក្នុងឯកសារថ្មី — កុំលុបម្តងទៀត (អាចលុបពណ៌ Logo ខ្លួនឯង)
            c["path"].setText(r["path"])
            c["info"].setText(f"{c['info'].text().replace('  ·  ⚡ បង្រួមរួច', '')}\n✓ បង្រួមរួច {overlay.fmt_size(r['before'])} → "
                              f"{overlay.fmt_size(r['after'])} · {r['width']}×{r['height']}")
            self._log(f"⚡ បង្រួម {os.path.basename(path)} → {os.path.basename(r['path'])} "
                      f"({overlay.fmt_size(r['before'])} → {overlay.fmt_size(r['after'])})")

        def failed(e):
            restore()
            c["info"].setText(f"⚠ បង្រួមមិនបាន: {e[-160:]}")

        worker = Worker(lambda: overlay.shrink(path, size, ref_w, key, strength, out_dir=OUTPUT_DIR))
        worker.done.connect(done)
        worker.failed.connect(failed)
        self._start_worker(worker)

    def _ad_shrink_button(self, key, info_key):
        btn = QPushButton("⚡ បង្រួម")
        btn.setToolTip("បង្រួម Ads ត្រឹម Full HD 30fps H.264 + AAC (ដូចទម្រង់លទ្ធផល) → សៀតចូលវីដេអូលឿន ឯកសារតូច\n"
                       "ឯកសារដើមមិនប៉ះពាល់ (បង្កើត <ឈ្មោះ>_small.mp4)")
        btn.clicked.connect(lambda: self._shrink_ad(key, info_key, btn))
        return btn

    def _shrink_ad(self, key, info_key, btn):
        a = self.ad
        path = a[key].text().strip()
        if not os.path.isfile(path):
            a[info_key].setText("⚠ ជ្រើសវីដេអូ Ads សិន")
            return
        if not self._check_ffmpeg():
            return
        btn.setEnabled(False)
        btn.setText("⏳ កំពុងបង្រួម...")

        def restore():
            btn.setEnabled(True)
            btn.setText("⚡ បង្រួម")

        def done(r):
            restore()
            a[key].setText(r["path"])
            a[info_key].setText(f"{a[info_key].text()}  ·  ✓ បង្រួមរួច {overlay.fmt_size(r['before'])} → "
                                f"{overlay.fmt_size(r['after'])}")
            self._log(f"⚡ បង្រួម Ads {os.path.basename(path)} → {os.path.basename(r['path'])} "
                      f"({overlay.fmt_size(r['before'])} → {overlay.fmt_size(r['after'])})")

        def failed(e):
            restore()
            a[info_key].setText(f"⚠ បង្រួមមិនបាន: {e[-160:]}")

        worker = Worker(lambda: ads_mod.shrink(path, out_dir=OUTPUT_DIR))
        worker.done.connect(done)
        worker.failed.connect(failed)
        self._start_worker(worker)

    def overlays(self):
        """spec ទាំងអស់ដែលបើក ហើយមានឯកសារ (សម្រាប់ video_dub.mix_and_split)"""
        specs = []
        for prefix, c in self.ov.items():
            path = c["path"].text().strip()
            if not c["on"].isChecked() or not os.path.isfile(path):
                continue
            spec = {"path": path, "key": c["key"].currentData(), "strength": c["strength"].value() / 100,
                    "pos": c["pos"].currentData(), "size": c["size"].value(), "margin": c["margin"].value(),
                    "opacity": c["opacity"].value(), "x": c["x"].value(), "y": c["y"].value(),
                    "mode": "timed" if prefix == "lt" else "always",
                    "kind": "lg" if prefix == "lg2" else prefix}  # Logo 2 ប្រើប្រអប់ធីក "Logo" ដដែល
            if prefix == "lt":
                spec.update(start=c["start"].value(), every=c["every"].value() * 60, show=c["show"].value(),
                            per_part=c["per_part"].isChecked())
            specs.append(spec)
        wm = self.watermark_spec()
        if wm:
            specs.append(wm)
        return specs

    def _overlay_preview(self):
        """Preview អន្តរកម្ម: វីដេអូ (ឬផ្ទៃពណ៌) + Logo / Lower third លើ ov_stage"""
        video, canvas = self._ov_source()
        self.ov_stage.set_source(video, canvas)
        self.ov_stage.sync()

    def _overlay_preview_image(self):
        if self._ov_pending:  # កំពុងគូរ → គូរម្តងទៀតពេលចប់
            self._ov_timer.start()
            return
        specs = self.overlays()
        if not specs:
            self._ov_pixmap = None
            self.ov_preview.setPixmap(QPixmap())
            self.ov_preview.setText("ជ្រើស Logo ឬ Lower third ដើម្បីមើលជាមុន")
            return
        if not ffmpeg_setup.available():
            self.ov_preview.setPixmap(QPixmap())
            self.ov_preview.setText(f"⚠ {ffmpeg_setup.MISSING_MSG}")
            return
        video, canvas = self._ov_source()
        out = os.path.join(tempfile.gettempdir(), "khmer_tts_overlay_preview.png")
        self._ov_pending = True

        def done(path):
            self._ov_pending = False
            self._ov_pixmap = QPixmap(path)
            self._show_ov_pixmap()

        def failed(e):
            self._ov_pending = False
            self.ov_preview.setPixmap(QPixmap())
            self.ov_preview.setText(f"⚠ មើលជាមុនមិនបាន\n{e[-200:]}")

        worker = Worker(lambda: overlay.render_preview(video, specs, out, canvas=canvas))
        worker.done.connect(done)
        worker.failed.connect(failed)
        self._start_worker(worker)

    def _overlay_clip(self):
        if not self._check_ffmpeg():
            return
        specs = self.overlays()
        if not specs:
            return self.set_status("សូមជ្រើស Logo ឬ Lower third ជាមុនសិន", True)
        video, canvas = self._ov_source()
        out = os.path.join(tempfile.gettempdir(), f"khmer_tts_preview_{int(time.time())}.mp4")
        self.btn_ov_clip.setEnabled(False)
        self.btn_ov_clip.setText("⏳ កំពុងបង្កើត Preview...")

        def reset():
            self.btn_ov_clip.setEnabled(True)
            self.btn_ov_clip.setText("▶ Preview វីដេអូ (~10វិ)")

        worker = Worker(lambda: overlay.render_preview_clip(video, specs, out, canvas=canvas))
        worker.done.connect(lambda path: (reset(), open_path(path)))
        worker.failed.connect(lambda e: (reset(), self.set_status(f"បង្កើត Preview មិនបាន: {e[-200:]}", True)))
        self._start_worker(worker)

    def _ov_source(self):
        """(វីដេអូ, canvas) សម្រាប់ Preview — Auto: វីដេអូក្នុងផ្ទាំង SRT (ឬ Folder ទីមួយក្នុង Auto)"""
        aspect = self.ov_aspect.currentData()
        video = self.video_path.text().strip()
        if not os.path.isfile(video):
            video = next((r["videos"][0] for r in self.batch_rows if r["videos"]), "")
        if aspect != "auto":
            self.ov_preview_note.setText(f"ផ្ទៃ {aspect} · Lower third លេចនៅវិនាទីទី 1 ក្នុង Preview វីដេអូ")
            return None, overlay.ASPECTS[aspect]
        if video:
            try:
                info = overlay.orientation(video)
            except Exception:  # noqa: BLE001
                info = ""
            self.ov_preview_note.setText(f"🎞 {os.path.basename(video)} · {info}")
            return video, None
        self.ov_preview_note.setText("គ្មានវីដេអូ — ប្រើផ្ទៃ 16:9 (ជ្រើស Aspect ratio ខាងលើដើម្បីប្តូរ)")
        return None, None

    def confirm_overlays(self, videos, specs=None, ads=None, use_ads=True):
        """បើមាន Logo/Lower third — បង្ហាញ Preview លើវីដេអូ ហើយចាំអ្នកប្រើចុច OK។
        videos = path មួយ ឬ [(ឈ្មោះ, path), ...] · specs/ads = ជ្រើសខ្លះ (None = ទាំងអស់ដែលបានបើក)"""
        specs = self.overlays() if specs is None else specs
        if isinstance(videos, str):
            videos = [(os.path.basename(videos), videos)]
        videos = [(n, p) for n, p in videos if p and os.path.isfile(p)]
        ads = (self.ads_spec() if ads is None else ads) if use_ads else None
        if not (specs or ads) or not self.ov_confirm.isChecked() or not videos:
            return True
        video = videos[0][1]
        result = OverlayConfirmDialog(self, videos, specs, ads).exec_()
        if result == OverlayConfirmDialog.EDIT:
            self._go_page(self.logo_page)
            if os.path.isfile(video) and not self.video_path.text().strip():
                self.video_path.setText(video)  # មើលជាមុនលើវីដេអូដដែល
            self.set_status("កែទីតាំង Logo / Lower third ហើយចុចដំណើរការម្តងទៀត")
        return result == QDialog.Accepted

    def _show_ov_pixmap(self):
        if self._ov_pixmap and not self._ov_pixmap.isNull():
            size = self.ov_preview.contentsRect().size()
            self.ov_preview.setPixmap(self._ov_pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_ov_pixmap", None):
            QTimer.singleShot(0, self._show_ov_pixmap)

    def _ov_groups(self):
        return [*self.ov.items(), ("ad", self.ad), ("wm", self.wm)]

    def _ov_values(self):
        """ការកំណត់ទាំងអស់ក្នុងផ្ទាំង Logo & Ads → dict {"lg_path": ..., ...} (សម្រាប់ settings និង Preset)"""
        values = {}
        for prefix, c in self._ov_groups():
            for key, widget in c.items():
                name = f"{prefix}_{key}"
                if isinstance(widget, QFontComboBox):
                    values[name] = widget.currentFont().family()
                elif isinstance(widget, QLineEdit):
                    values[name] = widget.text().strip()
                elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                    values[name] = widget.value()
                elif isinstance(widget, QComboBox):
                    values[name] = widget.currentData()
                elif isinstance(widget, QCheckBox):
                    values[name] = widget.isChecked()
        return values

    def _ov_apply(self, values, reset=False):
        """values ពី _ov_values() → widgets · reset=True: អ្វីដែលមិនមានក្នុង values → បិទ / ទទេ"""
        self._ov_loading = True
        try:
            for prefix, c in self._ov_groups():
                for key, widget in c.items():
                    name = f"{prefix}_{key}"
                    if key.startswith("info"):
                        continue
                    if name not in values:
                        if reset and isinstance(widget, QLineEdit) and key.startswith("path"):
                            widget.setText("")
                        elif reset and key == "on":
                            widget.setChecked(False)
                        continue
                    value = values[name]
                    if isinstance(widget, QFontComboBox):
                        widget.setCurrentFont(QFont(value))
                    elif isinstance(widget, QLineEdit):
                        widget.setText(value or "")
                    elif isinstance(widget, QSpinBox):
                        widget.setValue(int(float(value)))
                    elif isinstance(widget, QDoubleSpinBox):
                        widget.setValue(float(value))
                    elif isinstance(widget, QComboBox):
                        self._select_data(widget, value)
                    elif isinstance(widget, QCheckBox):
                        widget.setChecked(value in (True, "true", "1"))
        finally:
            self._ov_loading = False
        self._ov_timer.start(50)

    def _ov_load(self):
        s = self.settings
        self._select_data(self.ov_aspect, s.value("ov_aspect", "auto"))
        self._ov_apply({k[3:]: s.value(k) for k in s.allKeys()
                        if k.startswith("ov_") and k not in ("ov_aspect", "ov_presets_json", "ov_preset_current")})
        self._preset_refresh(s.value("ov_preset_current", ""))

    def _ov_save(self):
        s = self.settings
        s.setValue("ov_aspect", self.ov_aspect.currentData())
        for name, value in self._ov_values().items():
            s.setValue(f"ov_{name}", value)
        s.setValue("ov_preset_current", self.preset_combo.currentData() or "")

    # ---- Preset (Brand ផ្សេងៗ) ----
    def _preset_bar(self):
        box = QGroupBox("💾 Preset Brand")
        row = QHBoxLayout(box)
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(180)
        self.preset_combo.setToolTip("ជ្រើស Preset ដើម្បីប្តូរ Logo, Lower third, Watermark និង Ads ទាំងអស់ភ្លាមៗ")
        self.preset_combo.activated.connect(lambda _: self._preset_load())
        row.addWidget(self.preset_combo, 1)
        save = QPushButton("💾 រក្សាទុក")
        save.setToolTip("រក្សាទុកការកំណត់បច្ចុប្បន្នជា Preset (ដាក់ឈ្មោះ Brand)")
        save.clicked.connect(self._preset_save)
        row.addWidget(save)
        delete = QPushButton("🗑")
        delete.setToolTip("លុប Preset ដែលបានជ្រើស")
        delete.setFixedWidth(40)
        delete.setStyleSheet("padding:0")
        delete.clicked.connect(self._preset_delete)
        row.addWidget(delete)
        self._preset_refresh()
        return box

    def _presets(self):
        try:
            data = json.loads(self.settings.value("ov_presets_json", "") or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _preset_refresh(self, select=None):
        current = self.preset_combo.currentData() if select is None else select
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        names = sorted(self._presets(), key=str.lower)
        self.preset_combo.addItem("— ជ្រើស Preset —" if names else "— មិនទាន់មាន Preset —", "")
        for name in names:
            self.preset_combo.addItem(f"🏷 {name}", name)
        self._select_data(self.preset_combo, current or "")
        self.preset_combo.blockSignals(False)

    def _preset_load(self):
        name = self.preset_combo.currentData()
        values = self._presets().get(name) if name else None
        if values is None:
            return
        self._ov_apply(values, reset=True)
        self.settings.setValue("ov_preset_current", name)
        self.set_status(f"🏷 ប្រើ Preset “{name}”")

    def _preset_save(self):
        name, ok = QInputDialog.getText(self, "រក្សាទុក Preset", "ឈ្មោះ Preset (ឧ. ឈ្មោះ Brand / Page):",
                                        text=self.preset_combo.currentData() or "")
        name = name.strip()
        if not ok or not name:
            return
        presets = self._presets()
        if name in presets and name != self.preset_combo.currentData() and QMessageBox.question(
                self, "Preset", f"មាន Preset “{name}” រួចហើយ។ ជំនួសវា?") != QMessageBox.Yes:
            return
        presets[name] = self._ov_values()
        self.settings.setValue("ov_presets_json", json.dumps(presets, ensure_ascii=False))
        self._preset_refresh(name)
        self.settings.setValue("ov_preset_current", name)
        self.set_status(f"💾 បានរក្សាទុក Preset “{name}”")

    def _preset_delete(self):
        name = self.preset_combo.currentData()
        if not name:
            return self.set_status("សូមជ្រើស Preset ដែលចង់លុប", True)
        if QMessageBox.question(self, "លុប Preset", f"លុប Preset “{name}”?\n(ការកំណត់បច្ចុប្បន្នមិនប្រែប្រួលទេ)") \
                != QMessageBox.Yes:
            return
        presets = self._presets()
        presets.pop(name, None)
        self.settings.setValue("ov_presets_json", json.dumps(presets, ensure_ascii=False))
        self._preset_refresh("")
        self.set_status(f"🗑 បានលុប Preset “{name}”")

    # ================= Logo ប៉ុណ្ណោះ (វីដេអូដែលមានស្រាប់) =================
    BRAND_KINDS = [("lg", "🏷 Logo"), ("lt", "📺 Lower third"), ("wm", "💧 Watermark"), ("ad", "📢 Ads"),
                   ("nv", "🎤 លុបការនិយាយ")]

    def _build_brand_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        intro = QLabel("ដាក់ Logo, Lower third, Watermark, Ads ឬកាត់យកតែផ្នែកខ្លះ លើវីដេអូដែលមានស្រាប់ — "
                       "មិនបកប្រែ មិនប្តូរសំឡេង (រក្សាសំឡេងដើម)")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("ដាក់:"))
        self.brand_use = {}
        for kind, label in self.BRAND_KINDS:
            cb = QCheckBox(label)
            cb.setChecked(kind != "nv")  # លុបការនិយាយ — បិទជាលំនាំដើម
            if kind == "nv":
                cb.setToolTip("លុបសំឡេងនិយាយចេញ — រក្សាភ្លេង និងសូរផ្សេងៗ (Demucs AI)")
            self.brand_use[kind] = cb
            row.addWidget(cb)
        row.addStretch()
        edit = QPushButton("⚙ កំណត់")
        edit.setToolTip("កំណត់ Logo, Lower third, Watermark និង Ads ក្នុងផ្ទាំង 🏷 Logo & Ads")
        edit.clicked.connect(lambda: self._go_page(self.logo_page))
        row.addWidget(edit)
        lay.addLayout(row)
        self.brand_info = QLabel()
        self.brand_info.setProperty("role", "muted")
        self.brand_info.setWordWrap(True)
        lay.addWidget(self.brand_info)

        lay.addWidget(QLabel("វីដេអូ — អាចជ្រើសច្រើន (ដំណើរការម្តងមួយតាមលំដាប់)"))
        self.brand_list = FileListBox("ជ្រើសវីដេអូ")
        lay.addWidget(self.brand_list, 1)

        trim = QHBoxLayout()
        self.brand_trim = QCheckBox("✂ កាត់យកតែ")
        self.brand_trim.setToolTip("ឧ. វីដេអូ 20 នាទី → យកតែ 10 នាទីដំបូង")
        self.brand_trim_start = QTimeEdit(QTime(0, 0, 0))
        self.brand_trim_len = QTimeEdit(QTime(0, 10, 0))
        for t in (self.brand_trim_start, self.brand_trim_len):
            t.setDisplayFormat("H:mm:ss")
        self.brand_trim_snap = QCheckBox("បញ្ចប់នៅចន្លោះស្ងាត់")
        self.brand_trim_snap.setChecked(True)
        self.brand_trim_snap.setToolTip(f"បញ្ចប់នៅចន្លោះស្ងាត់មុនចំណុចបញ្ចប់ (ក្នុង {video_dub.SNAP_BACK} វិនាទី) — "
                                        "មិនកាត់ពាក់កណ្តាលប្រយោគ")
        for widget in (self.brand_trim, QLabel("ចាប់ពី"), self.brand_trim_start, QLabel("ប្រវែង"),
                       self.brand_trim_len, self.brand_trim_snap):
            trim.addWidget(widget)
        trim.addStretch()
        lay.addLayout(trim)
        self.brand_trim.toggled.connect(
            lambda on: [x.setEnabled(on) for x in (self.brand_trim_start, self.brand_trim_len, self.brand_trim_snap)])
        self.brand_trim.toggled.emit(self.brand_trim.isChecked())

        self.brand_part = QSpinBox()
        self.brand_part.setRange(0, 120)
        self.brand_part.setValue(0)
        self.brand_part.setSuffix(" នាទី")
        self.brand_part.setSpecialValueText("មិនកាត់")
        opt = QHBoxLayout()
        opt.addWidget(QLabel("កាត់ជាផ្នែក"))
        opt.addWidget(self.brand_part)
        opt.addSpacing(16)
        self.brand_one_dir = QCheckBox("📁 ដាក់វីដេអូទាំងអស់ក្នុង Folder តែមួយ")
        self.brand_one_dir.setToolTip("វីដេអូទាំងអស់ដែលដាក់ Logo រួច → Folder តែមួយក្នុងថត Output\n"
                                      "(ឈ្មោះដូចវីដេអូដើម · កាត់ជាផ្នែក → <ឈ្មោះ>_part01.mp4 ...)")
        self.brand_dir_name = QLineEdit()
        self.brand_dir_name.setPlaceholderText("ឈ្មោះ Folder (ទទេ = Logo_ថ្ងៃខែ_ម៉ោង)")
        self.brand_dir_name.setMaximumWidth(300)
        self.brand_one_dir.toggled.connect(self.brand_dir_name.setEnabled)
        self.brand_dir_name.setEnabled(False)
        opt.addWidget(self.brand_one_dir)
        opt.addWidget(self.brand_dir_name)
        opt.addStretch()
        lay.addLayout(opt)
        note = QLabel("ការកាត់ និង Ads កណ្តាលស្ថិតនៅចន្លោះស្ងាត់ក្នុងសំឡេងដើម (មិនកាត់ពាក់កណ្តាលប្រយោគ) · "
                      "លទ្ធផលនៅក្នុងថត Output (ប៊ូតុង 💾 ខាងក្រោម)")
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        lay.addWidget(note)

        row = QHBoxLayout()
        row.addWidget(self._run_button("🎨 ចាប់ផ្តើម", self.run_brand))
        self.btn_brand_stop = QPushButton("■ បញ្ឈប់បន្ទាប់ពីវីដេអូនេះ")
        self.btn_brand_stop.setEnabled(False)
        self.btn_brand_stop.clicked.connect(self._brand_request_stop)
        row.addWidget(self.btn_brand_stop)
        row.addStretch()
        lay.addLayout(row)
        for cb in self.brand_use.values():
            cb.toggled.connect(lambda _: self._brand_summary())
        self.brand_trim.toggled.connect(lambda _: self._brand_summary())
        self.brand_active, self.brand_queue = False, []
        return w

    def _brand_selection(self):
        """(overlays, ads) ដែលបានធីក ហើយបានកំណត់ក្នុងផ្ទាំង Logo & Ads"""
        overlays = [o for o in self.overlays() if self.brand_use[o["kind"]].isChecked()]
        ads = self.ads_spec() if self.brand_use["ad"].isChecked() else None
        return overlays, ads

    def _brand_summary(self):
        """ធីកបានតែអ្វីដែលបានកំណត់រួច — ប្រាប់អ្វីដែលនឹងធ្វើ"""
        ready = {o["kind"] for o in self.overlays()} | ({"ad"} if self.ads_spec() else set()) | {"nv"}
        for kind, cb in self.brand_use.items():
            cb.setEnabled(kind in ready)
            if kind != "nv":
                cb.setToolTip("" if kind in ready else "មិនទាន់កំណត់ ឬមិនទាន់បើកក្នុងផ្ទាំង 🏷 Logo & Ads")
        overlays, ads = self._brand_selection()
        names = [label for kind, label in self.BRAND_KINDS
                 if kind in ready and self.brand_use[kind].isChecked()]
        if self.brand_trim.isChecked():
            names.append("✂ កាត់")
        if names:
            self.brand_info.setText("នឹងធ្វើ: " + " · ".join(names))
        else:
            self.brand_info.setText("⚠ មិនទាន់ជ្រើសអ្វីទេ — ធីក Logo / Ads ឬ ✂ កាត់យកតែ "
                                    "(កំណត់ Logo, Ads ក្នុងផ្ទាំង 🏷 Logo & Ads)")
        return bool(names)

    def _brand_trim(self):
        if not self.brand_trim.isChecked():
            return None
        start = QTime(0, 0).secsTo(self.brand_trim_start.time())
        length = QTime(0, 0).secsTo(self.brand_trim_len.time())
        return {"start": start, "length": length, "snap": self.brand_trim_snap.isChecked()} if length > 0 else None

    def run_brand(self):
        if self.busy or self.brand_active or not self._check_ffmpeg():
            return
        paths = [p for p in self.brand_list.paths() if os.path.isfile(p)]
        if not paths:
            return self.set_status("សូមជ្រើសវីដេអូ", True)
        if not self._brand_summary():
            return self.set_status("សូមធីក Logo / Ads ឬ ✂ កាត់យកតែ", True)
        trim = self._brand_trim()
        if self.brand_trim.isChecked() and not trim:
            return self.set_status("សូមកំណត់ប្រវែងដែលត្រូវកាត់យក", True)
        overlays, ads = self._brand_selection()
        if not self.confirm_overlays([(os.path.basename(p), p) for p in paths], overlays, ads, use_ads=bool(ads)):
            return
        self.brand_queue, self.brand_total, self.brand_done = list(paths), len(paths), []
        self.brand_active, self.brand_stop = True, False
        self.btn_brand_stop.setEnabled(True)
        self.brand_t0 = time.time()
        novocal = self.brand_use["nv"].isChecked()
        if not self._need_novocal(novocal, self.run_brand):
            return
        self.brand_specs = (overlays, ads, self.brand_part.value() * 60, trim, novocal)
        self.brand_dir = None
        if self.brand_one_dir.isChecked():  # លទ្ធផលទាំងអស់ → Folder តែមួយ
            name = backend.safe_name(self.brand_dir_name.text().strip()) or f"Logo_{time.strftime('%Y%m%d_%H%M')}"
            self.brand_dir = os.path.join(OUTPUT_DIR, name)
            os.makedirs(self.brand_dir, exist_ok=True)
            self._log(f"   📁 លទ្ធផលទាំងអស់ → {out_label()}/{name}")
        what = self.brand_info.text().replace("នឹងធ្វើ: ", "")
        self._log(f"🎨 {len(paths)} វីដេអូ — {what}")
        self._brand_next()

    def _brand_next(self):
        if self.brand_stop or not self.brand_queue:
            return self._brand_finish()
        video = self.brand_queue.pop(0)
        n = self.brand_total - len(self.brand_queue)
        name = os.path.basename(video)
        overlays, ads, part_sec, trim, novocal = self.brand_specs
        parts = ["ដាក់ Logo" if overlays else "", "Ads" if ads else "", "កាត់ជាផ្នែក" if part_sec else ""]
        s_video = " + ".join(x for x in parts if x) or "រក្សាទុកវីដេអូ"
        s_scan, s_trim, s_sep = "រកចន្លោះស្ងាត់", "✂ កាត់យកតែផ្នែក", "🎤 លុបការនិយាយ"
        self.begin_stages(f"🎨 {n}/{self.brand_total}: {name}",
                          [s_scan] + ([s_trim] if trim else []) + ([s_sep] if novocal else []) + [s_video])
        self.enter_stage(s_scan)
        suffix = ("_cut" if trim else "") + ("_novocal" if novocal and not (overlays or ads) else "")
        base = (backend.safe_name(os.path.splitext(name)[0]) or "video") + f"{suffix}_{time.strftime('%Y%m%d_%H%M%S')}"
        job = video_dub.start_brand_job(video, OUTPUT_DIR, base, overlays, ads, part_sec, trim, novocal)
        self.set_busy(True, f"{name}: កំពុងរកចន្លោះស្ងាត់...")

        def done(s):
            if self.brand_dir:
                s["folder"] = self._brand_gather(os.path.join(OUTPUT_DIR, s["folder"]), os.path.splitext(name)[0])
            self.brand_done.append(os.path.join(OUTPUT_DIR, s["folder"]))
            extra = f" · Ads {s['ads_inserted']}" if s.get("ads_inserted") else ""
            if s.get("trimmed"):
                extra += f" · ✂ {fmt_dur(s['trimmed'][0])}–{fmt_dur(s['trimmed'][1])}"
            self.set_result(os.path.join(OUTPUT_DIR, s["folder"]),
                            f"{name}: រួចរាល់ {len(s['parts'])} ផ្នែក{extra} → {out_label()}/{s['folder']}")
            QTimer.singleShot(200, self._brand_next)

        stage = {"analyzing": s_scan, "trimming": s_trim, "separating": s_sep}
        self.watch_job(job, lambda s: f"{name}: " + ("កំពុងកាត់..." if s["status"] == "trimming"
                                                      else "កំពុងរកចន្លោះស្ងាត់..."), done,
                       lambda s: stage.get(s["status"], s_video))

    def _brand_gather(self, src_dir, stem):
        """ផ្លាស់ឯកសារពី Folder ផ្ទាល់ខ្លួនរបស់វីដេអូ → Folder តែមួយ (self.brand_dir) · ត្រឡប់ path ធៀប OUTPUT_DIR"""
        stem = backend.safe_name(stem) or "video"
        files = sorted(f for f in os.listdir(src_dir) if f.lower().endswith(".mp4"))

        def free(name):
            base, ext = os.path.splitext(name)
            path, k = os.path.join(self.brand_dir, name), 2
            while os.path.exists(path):
                path, k = os.path.join(self.brand_dir, f"{base}_{k}{ext}"), k + 1
            return path

        for i, f in enumerate(files, 1):
            shutil.move(os.path.join(src_dir, f), free(f"{stem}.mp4" if len(files) == 1 else f"{stem}_part{i:02d}.mp4"))
        shutil.rmtree(src_dir, ignore_errors=True)
        return os.path.relpath(self.brand_dir, OUTPUT_DIR)

    def _brand_failed(self):
        QTimer.singleShot(200, self._brand_next)

    def _brand_request_stop(self):
        self.brand_stop = True
        self.btn_brand_stop.setEnabled(False)
        self.set_status("នឹងបញ្ឈប់បន្ទាប់ពីវីដេអូនេះចប់")

    def _brand_finish(self):
        self.brand_active = False
        self.btn_brand_stop.setEnabled(False)
        done, left = len(self.brand_done), len(self.brand_queue)
        msg = (f"🎨 ចប់ — ✓ {done}/{self.brand_total}" + (f" · បញ្ឈប់ (នៅសល់ {left})" if left else "") +
               f" · សរុប {fmt_dur(time.time() - self.brand_t0)}")
        if getattr(self, "brand_dir", None) and done:
            msg += f" → {out_label()}/{os.path.basename(self.brand_dir)}"
            self.last_result = self.brand_dir
            for b in (self.btn_open_last, self.btn_reveal_last):
                b.setEnabled(True)
        self._log(msg)
        self.set_status(msg, done < self.brand_total)

    # ================= Auto (Folder) =================
    B_ON, B_NAME, B_VIDEOS, B_SRT, B_STATUS = range(5)

    def _build_batch_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        intro = QLabel("Folder នីមួយៗ = រឿងមួយ (វីដេអូ Part + .srt) → Merge → ដាក់សំឡេង TTS → កាត់ជាផ្នែក")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        buttons = QHBoxLayout()
        for text, fn in [("➕ បន្ថែម Folder", self._batch_add_folder),
                         ("➕ បន្ថែម Folder មេ (Folder រងទាំងអស់)", self._batch_add_parent),
                         ("✕ លុប", self._batch_remove), ("សម្អាត", self._batch_clear)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        buttons.addStretch()
        lay.addLayout(buttons)

        self.batch_rows = []
        t = self.batch_table = QTableWidget(0, 5)
        t.setHorizontalHeaderLabels(["", "រឿង (Folder)", "វីដេអូ", "SRT (ចុចពីរដងដើម្បីប្តូរ)", "ស្ថានភាព"])
        hdr = t.horizontalHeader()
        for col, mode in [(0, QHeaderView.ResizeToContents), (1, QHeaderView.Stretch),
                          (2, QHeaderView.ResizeToContents), (3, QHeaderView.Stretch), (4, QHeaderView.Stretch)]:
            hdr.setSectionResizeMode(col, mode)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(34)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setMinimumHeight(180)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.cellDoubleClicked.connect(self._batch_pick_srt)
        lay.addWidget(t, 1)

        self.batch_keep_merged = QCheckBox("រក្សាទុកវីដេអូដែលបាន Merge (មុនដាក់សំឡេង) ក្នុងថត Output")
        lay.addWidget(self.batch_keep_merged)
        self.batch_keep_full = QCheckBox("🎞 រក្សាទុកវីដេអូពេញដែល Merge + សំឡេងបកប្រែរួច (ក្រៅពីផ្នែកៗ)")
        self.batch_keep_full.setToolTip(self.keep_full.toolTip())
        self.batch_keep_full.toggled.connect(self.keep_full.setChecked)  # ការកំណត់តែមួយជាមួយផ្ទាំង SRT
        self.keep_full.toggled.connect(self.batch_keep_full.setChecked)
        self.part_minutes.valueChanged.connect(lambda v: self.batch_keep_full.setEnabled(v > 0))
        lay.addWidget(self.batch_keep_full)
        note = QLabel("ប្រើការកំណត់សំឡេងខាងស្តាំ និងផ្ទាំង SRT (Mute សំឡេងដើម, កាត់ជាផ្នែក) · "
                      "SRT មួយក្នុងមួយ Part → បញ្ចូលគ្នាដោយស្វ័យប្រវត្តិ")
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        lay.addWidget(note)

        row = QHBoxLayout()
        row.addWidget(self._run_button("⚡ ចាប់ផ្តើម Auto", self.run_batch))
        self.btn_batch_stop = QPushButton("■ បញ្ឈប់បន្ទាប់ពី Folder នេះ")
        self.btn_batch_stop.setEnabled(False)
        self.btn_batch_stop.clicked.connect(self._batch_request_stop)
        row.addWidget(self.btn_batch_stop)
        self.batch_summary = QLabel()
        row.addWidget(self.batch_summary)
        row.addStretch()
        lay.addLayout(row)

        self.batch_active = False
        self.batch_queue, self.batch_cur, self.batch_tmp = [], None, None
        return w

    @staticmethod
    def _scan_folder(folder):
        files = [f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f)) and not f.startswith("._")]
        videos = sorted((os.path.join(folder, f) for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT),
                        key=lambda p: natural_key(os.path.basename(p)))
        srts = sorted((os.path.join(folder, f) for f in files if f.lower().endswith(".srt")),
                      key=lambda p: natural_key(os.path.basename(p)))
        return videos, srts

    def _batch_add(self, folders):
        known = {r["folder"] for r in self.batch_rows}
        added = 0
        for folder in folders:
            folder = os.path.normpath(folder)
            if folder in known:
                continue
            videos, srts = self._scan_folder(folder)
            if not videos:
                continue
            self.batch_rows.append({"folder": folder, "videos": videos, "srts": srts, "status": "waiting", "msg": ""})
            added += 1
        self._batch_render()
        self.set_status(f"បានបន្ថែម {added} Folder" if added else "រកមិនឃើញ Folder ដែលមានវីដេអូ", not added)

    def _batch_add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "ជ្រើស Folder រឿង")
        if folder:
            self._batch_add([folder])

    def _batch_add_parent(self):
        parent = QFileDialog.getExistingDirectory(self, "ជ្រើស Folder មេ (ដែលមាន Folder រឿងនៅខាងក្នុង)")
        if not parent:
            return
        subs = sorted((os.path.join(parent, d) for d in os.listdir(parent) if os.path.isdir(os.path.join(parent, d))),
                      key=lambda p: natural_key(os.path.basename(p)))
        self._batch_add([parent] + subs)

    def _batch_remove(self):
        if self.batch_active:
            return
        rows = sorted({i.row() for i in self.batch_table.selectedIndexes()}, reverse=True)
        for r in rows:
            del self.batch_rows[r]
        self._batch_render()

    def _batch_clear(self):
        if not self.batch_active:
            self.batch_rows = []
            self._batch_render()

    def _batch_srt_text(self, row):
        srts, n = row["srts"], len(row["videos"])
        if not srts:
            return "⚠ គ្មាន SRT — ចុចពីរដងដើម្បីជ្រើស"
        if len(srts) == 1:
            return os.path.basename(srts[0])
        if len(srts) == n:
            return f"{len(srts)} ឯកសារ → បញ្ចូលគ្នាតាម Part"
        return f"⚠ {len(srts)} ឯកសារ (≠ {n} វីដេអូ) — ប្រើ {os.path.basename(srts[0])}"

    _STATUS = {"waiting": ("○ រង់ចាំ", "muted"), "running": ("● កំពុងដំណើរការ...", "accent"),
               "done": ("✓ រួចរាល់", "success"), "failed": ("✕ បរាជ័យ", "error"), "skipped": ("— រំលង", "warn")}

    def _batch_render(self):
        t = self.batch_table
        checked = [t.item(r, 0).checkState() == Qt.Checked if t.item(r, 0) else True for r in range(t.rowCount())]
        t.setRowCount(len(self.batch_rows))
        for r, row in enumerate(self.batch_rows):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on.setCheckState(Qt.Checked if (checked[r] if r < len(checked) else True) else Qt.Unchecked)
            size = sum(os.path.getsize(v) for v in row["videos"] if os.path.exists(v))
            text, color = self._STATUS[row["status"]]
            items = [on, QTableWidgetItem(os.path.basename(row["folder"])),
                     QTableWidgetItem(f"{len(row['videos'])} Part · {fmt_size(size)}"),
                     QTableWidgetItem(self._batch_srt_text(row)),
                     QTableWidgetItem(f"{text} {row['msg']}".strip())]
            items[1].setToolTip(row["folder"])
            items[2].setToolTip("\n".join(os.path.basename(v) for v in row["videos"]))
            items[3].setToolTip("\n".join(row["srts"]))
            items[4].setForeground(QColor(theme.C[color]))
            items[4].setToolTip(row["msg"])
            for col, item in enumerate(items):
                t.setItem(r, col, item)
        done = sum(r["status"] == "done" for r in self.batch_rows)
        failed = sum(r["status"] == "failed" for r in self.batch_rows)
        self.batch_summary.setText(f"{len(self.batch_rows)} រឿង · ✓ {done} · ✕ {failed}" if self.batch_rows else "")

    def _batch_pick_srt(self, r, col):
        if col != self.B_SRT or self.batch_active:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "ជ្រើស SRT (មួយ ឬមួយក្នុងមួយ Part)",
                                                self.batch_rows[r]["folder"], "SRT (*.srt)")
        if paths:
            self.batch_rows[r]["srts"] = sorted(paths, key=lambda p: natural_key(os.path.basename(p)))
            self._batch_render()

    def _batch_request_stop(self):
        self.batch_stop = True
        self.btn_batch_stop.setEnabled(False)
        self.set_status("នឹងបញ្ឈប់បន្ទាប់ពី Folder នេះចប់")

    @staticmethod
    def _batch_load_cues(row):
        """អាន SRT — បើមាន SRT មួយក្នុងមួយ Part បញ្ចូលគ្នាដោយបន្ថែមរយៈពេលនៃ Part មុនៗ"""
        def read(path):
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                return srt_dub.parse_srt(f.read())
        srts, videos, notes = row["srts"], row["videos"], []
        if len(srts) > 1 and len(srts) == len(videos):
            cues, offset = [], 0
            for srt, video in zip(srts, videos):
                for c in read(srt):
                    cues.append(dict(c, start=c["start"] + offset, end=c["end"] + offset, index=len(cues) + 1))
                offset += int(video_dub.probe(video)[0] * 1000)
            notes.append(f"បញ្ចូល SRT {len(srts)} ឯកសារ")
        else:
            if len(srts) > 1:
                notes.append(f"SRT {len(srts)} ≠ វីដេអូ {len(videos)} — ប្រើតែ {os.path.basename(srts[0])}")
            cues = read(srts[0])
        if not cues:
            raise RuntimeError("SRT គ្មាន subtitle")
        return cues, notes

    def run_batch(self):
        if self.busy or self.batch_active or not self._check_ffmpeg():
            return
        if not self._need_novocal(self.orig_novocal.isChecked(), self.run_batch):
            return
        t = self.batch_table
        queue = []
        for r, row in enumerate(self.batch_rows):
            if t.item(r, 0).checkState() != Qt.Checked:
                continue
            row["videos"] = [v for v in row["videos"] if os.path.exists(v)]
            if not row["videos"] or not row["srts"]:
                row.update(status="skipped", msg="គ្មានវីដេអូ" if not row["videos"] else "គ្មាន SRT")
                continue
            row.update(status="waiting", msg="")
            queue.append(r)
        self._batch_render()
        if not queue:
            return self.set_status("គ្មាន Folder ដែលត្រៀមរួច (ត្រូវមានវីដេអូ និង SRT)", True)
        if not self.confirm_overlays([(os.path.basename(self.batch_rows[r]["folder"]),
                                       self.batch_rows[r]["videos"][0]) for r in queue]):
            return
        self.batch_queue, self.batch_total = queue, len(queue)
        self.batch_active, self.batch_stop = True, False
        self.btn_batch_stop.setEnabled(True)
        self.batch_t0 = time.time()
        self._log(f"⚡ Auto — {len(queue)} Folder")
        self._batch_next()

    def _batch_next(self):
        if self.batch_stop or not self.batch_queue:
            return self._batch_finish()
        r = self.batch_cur = self.batch_queue.pop(0)
        row = self.batch_rows[r]
        row.update(status="running", msg="")
        self._batch_render()
        name = os.path.basename(row["folder"])
        base = backend.safe_name(name) or "video"
        n = self.batch_total - len(self.batch_queue)
        dub = self.dub_stages(True)
        merge = len(row["videos"]) > 1
        self.begin_stages(f"Auto {n}/{self.batch_total}: {name}", ["អាន SRT"] + dub)
        self.enter_stage("អាន SRT")

        def start_dub(video, cues):
            try:
                args = self._dub_args(cues)
            except backend.BadRequest as e:
                return self.fail(str(e))
            self._start_video_dub(args, video, f"{base}_dub_{time.strftime('%Y%m%d_%H%M%S')}", dub, done)

        def after_cues(result):
            cues, notes = result
            for note in notes:
                self._log(f"   {note}")
            if not merge:
                return start_dub(row["videos"][0], cues)
            out_dir = OUTPUT_DIR if self.batch_keep_merged.isChecked() else tempfile.mkdtemp(prefix="auto_merge_")
            self.batch_tmp = None if out_dir == OUTPUT_DIR else out_dir
            # Merge ស្របពេលជាមួយការបង្កើតសំឡេង (សំឡេងមិនត្រូវការវីដេអូទេ) — ដាក់សំឡេងចូលពេល Merge ចប់
            merge_job = video_merge.start_job(row["videos"], out_dir, base, False, [])
            self._log(f"   🧩 Merge {len(row['videos'])} Part ស្របពេលជាមួយការបង្កើតសំឡេង")

            def merged_video(tts_job):
                while True:
                    m = srt_dub.jobs[merge_job]
                    if m["status"] == "done":
                        return os.path.join(out_dir, m["file"])
                    if m["status"] == "error":
                        raise RuntimeError(f"Merge: {m['error']}")
                    tts_job["status"] = "merging"
                    time.sleep(0.3)
            start_dub(merged_video, cues)

        def done(s):
            row.update(status="done", msg=f"{len(s['parts'])} ផ្នែក → {out_label()}/{s['folder']}")
            self._batch_cleanup_tmp()
            self._batch_render()
            self.set_result(os.path.join(OUTPUT_DIR, s["folder"]), f"{name}: រួចរាល់ {len(s['parts'])} ផ្នែក")
            QTimer.singleShot(200, self._batch_next)

        self.run_sync(lambda: self._batch_load_cues(row), f"{name}: កំពុងអាន SRT...", after_cues)

    def _batch_failed(self, msg):
        """ហៅពី fail() — សម្គាល់ Folder នេះថាបរាជ័យ ហើយបន្តទៅ Folder បន្ទាប់"""
        if self.batch_cur is not None:
            self.batch_rows[self.batch_cur].update(status="failed", msg=msg)
        self._batch_cleanup_tmp()
        self._batch_render()
        QTimer.singleShot(200, self._batch_next)

    def _batch_cleanup_tmp(self):
        if self.batch_tmp:
            shutil.rmtree(self.batch_tmp, ignore_errors=True)
            self.batch_tmp = None

    def _batch_finish(self):
        self.batch_active, self.batch_cur = False, None
        self.btn_batch_stop.setEnabled(False)
        rows = self.batch_rows
        done = sum(r["status"] == "done" for r in rows)
        failed = sum(r["status"] == "failed" for r in rows)
        left = sum(r["status"] == "waiting" for r in rows)
        msg = (f"Auto ចប់ — ✓ {done} · ✕ {failed}" + (f" · បញ្ឈប់ (នៅសល់ {left})" if left else "") +
               f" · សរុប {fmt_dur(time.time() - self.batch_t0)}")
        self._log(f"⚡ {msg}")
        self.set_status(msg, failed > 0)
        self._batch_render()

    def _build_files_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.files_tree = QTreeWidget()
        self.files_tree.setHeaderLabels(["ឈ្មោះ", "ប្រភេទ", "ទំហំ", "ពេលវេលា"])
        self.files_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.files_tree.setAlternatingRowColors(True)
        self.files_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files_tree.itemDoubleClicked.connect(lambda item, _: open_path(item.data(0, Qt.UserRole)))
        lay.addWidget(self.files_tree, 1)
        row = QHBoxLayout()
        for text, fn in [("↻ ផ្ទុកឡើងវិញ", self.refresh_files), ("▶ បើក", self._files_open),
                         ("📂 បង្ហាញក្នុងថត", self._files_reveal), ("🎬 Merge", self._files_merge),
                         ("🔇 Mute", self._files_mute), ("📝 ប្រើ SRT នេះ", self._files_use_srt),
                         ("📁 ថត Output", lambda: open_path(OUTPUT_DIR))]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        return w

    def _build_status_bar(self):
        box = QGroupBox("📊 ដំណើរការ")
        lay = QVBoxLayout(box)

        # ជួរដំណាក់កាល: ✓ រួច → ● កំពុងធ្វើ → ○ រង់ចាំ   ·   ⏱ ពេលវេលា
        top = QHBoxLayout()
        self.stage_label = QLabel()
        self.stage_label.setObjectName("stageLabel")
        self.stage_label.setTextFormat(Qt.RichText)
        self.stage_label.setWordWrap(True)
        top.addWidget(self.stage_label, 1)
        self.elapsed = QLabel()
        self.elapsed.setProperty("role", "muted")
        top.addWidget(self.elapsed)
        lay.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setValue(0)
        lay.addWidget(self.progress)

        row = QHBoxLayout()
        self.status = QLabel("រួចរាល់")
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.btn_log = QPushButton("📜 កំណត់ហេតុ")
        self.btn_log.setCheckable(True)
        self.btn_log.setChecked(True)
        row.addWidget(self.btn_log)
        self.btn_open_last = QPushButton("▶ បើកលទ្ធផល")
        self.btn_reveal_last = QPushButton("📂 បង្ហាញក្នុងថត")
        for b in (self.btn_open_last, self.btn_reveal_last):
            b.setEnabled(False)
            row.addWidget(b)
        self.btn_open_last.clicked.connect(lambda: open_path(self.last_result))
        self.btn_outdir = QPushButton()
        menu = QMenu(self.btn_outdir)
        menu.addAction("📂 ជ្រើសថតថ្មី...", self._choose_output_dir)
        menu.addAction("📁 បើកថត", lambda: open_path(OUTPUT_DIR))
        menu.addAction(f"↺ ប្រើថតដើម ({os.path.basename(DEFAULT_OUTPUT_DIR)})", lambda: self.set_output_dir(DEFAULT_OUTPUT_DIR))
        self.btn_outdir.setMenu(menu)
        self.btn_outdir.setObjectName("ghost")
        row.addWidget(self.btn_outdir)
        self._sync_outdir_button()
        self.btn_reveal_last.clicked.connect(lambda: reveal(self.last_result))
        lay.addLayout(row)

        self.warnings = QLabel()
        self.warnings.setProperty("role", "warn")
        self.warnings.setWordWrap(True)
        self.warnings.hide()
        lay.addWidget(self.warnings)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(72)
        self.log.setPlaceholderText("កំណត់ហេតុ — ដំណាក់កាលនីមួយៗ និងរយៈពេលរបស់វានឹងបង្ហាញនៅទីនេះ")
        self.log.setStyleSheet("font-size:9pt; font-family:Consolas, 'Kantumruy Pro';")
        self.btn_log.toggled.connect(self.log.setVisible)
        lay.addWidget(self.log)

        self.stage_names, self.stage_idx, self.stage_state = [], -1, "idle"
        self.run_t0 = self.stage_t0 = 0.0
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)
        self._render_stages()

        outer = QVBoxLayout()
        outer.addWidget(box)
        return outer

    # ================= stages (ដំណាក់កាល) =================
    def begin_stages(self, title, names):
        """ចាប់ផ្តើមការងារថ្មី — names = បញ្ជីដំណាក់កាលតាមលំដាប់"""
        self.stage_names, self.stage_idx, self.stage_state = list(names), -1, "running"
        self.run_t0 = self.stage_t0 = time.time()
        self._log(f"▶ {title}")
        self.clock.start(1000)
        self._render_stages()
        self._tick()

    def enter_stage(self, name):
        if self.stage_state != "running" or name not in self.stage_names:
            return
        idx = self.stage_names.index(name)
        if idx <= self.stage_idx:
            return
        if self.stage_idx >= 0:
            self._log(f"   ✓ {self.stage_names[self.stage_idx]} ({time.time() - self.stage_t0:.1f}s)")
        for skipped in self.stage_names[self.stage_idx + 1:idx]:  # ដំណាក់កាលដែលចប់លឿនពេក (ឧ. cache)
            self._log(f"   ✓ {skipped} (< 0.5s)")
        self.stage_idx, self.stage_t0 = idx, time.time()
        self._log(f"   ● {name}...")
        self._render_stages()

    def finish_stages(self, ok, msg=""):
        if self.stage_state != "running":
            return
        if ok:
            if self.stage_idx >= 0:
                self._log(f"   ✓ {self.stage_names[self.stage_idx]} ({time.time() - self.stage_t0:.1f}s)")
            self.stage_idx = len(self.stage_names)
            self._log(f"✔ រួចរាល់ — សរុប {time.time() - self.run_t0:.1f}s" + (f" · {msg}" if msg else ""))
        else:
            self._log(f"✕ បរាជ័យ: {msg}")
        self.stage_state = "done" if ok else "failed"
        self.clock.stop()
        self._tick()
        self._render_stages()

    def _render_stages(self):
        c = theme.C
        if not self.stage_names:
            self.stage_label.setText(f"<span style='color:{c['faint']}'>✨ មិនទាន់មានការងារ — ជ្រើសផ្ទាំងមួយ ហើយចាប់ផ្តើម</span>")
            return
        parts = []
        for i, name in enumerate(self.stage_names):
            if i < self.stage_idx:
                parts.append(f"<span style='color:{c['success']}'>✓ {name}</span>")
            elif i == self.stage_idx and self.stage_state == "failed":
                parts.append(f"<b style='color:{c['error']}'>✕ {name}</b>")
            elif i == self.stage_idx:
                parts.append(f"<b style='color:{c['accent']}'>● {name}</b>")
            elif self.stage_state == "failed" and self.stage_idx < 0 and i == 0:
                parts.append(f"<b style='color:{c['error']}'>✕ {name}</b>")
            else:
                parts.append(f"<span style='color:{c['faint']}'>○ {name}</span>")
        step = min(self.stage_idx + 1, len(self.stage_names))
        head = f"<b style='color:{c['accent2']}'>ដំណាក់កាល {step}/{len(self.stage_names)}</b> &nbsp; " if self.stage_state == "running" else ""
        self.stage_label.setText(head + f" <span style='color:{c['faint']}'>→</span> ".join(parts))

    def _tick(self):
        if not self.stage_names:
            self.elapsed.setText("")
            return
        total = fmt_dur(time.time() - self.run_t0)
        if self.stage_state == "running" and 0 <= self.stage_idx < len(self.stage_names):
            self.elapsed.setText(f"⏱ {total} · ដំណាក់កាលនេះ {fmt_dur(time.time() - self.stage_t0)}")
        else:
            self.elapsed.setText(f"⏱ {total}")

    def _log(self, line):
        self.log.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {line}")

    # ================= voices =================
    def engine(self):
        return "gemini" if self.rb_gemini.isChecked() else "edge"

    def load_edge_voices(self):
        def done(voices):
            self.edge_voices = voices
            self._fill_edge_langs()
        worker = Worker(backend.get_edge_voices)
        worker.done.connect(done)
        worker.failed.connect(lambda e: (self.set_status(f"មិនអាចទាញយកបញ្ជីសំឡេង Edge ({e}) — ប្រើសំឡេងខ្មែរ", True),
                                         self._fill_edge_langs()))
        self._start_worker(worker)

    def _fill_edge_langs(self):
        langs = sorted({v["locale"] for v in self.edge_voices}, key=lambda l: (not l.startswith("km"), l))
        self.edge_lang.blockSignals(True)
        self.edge_lang.clear()
        self.edge_lang.addItems(langs)
        saved = self.settings.value("edge_lang", "km-KH")
        self.edge_lang.setCurrentText(saved if saved in langs else langs[0])
        self.edge_lang.blockSignals(False)
        self._fill_edge_voices()

    def _voice_label(self, v, prefix=""):
        return f"{v['name'].replace(prefix, '')} ({GENDER_KM.get(v['gender'].lower(), '?')})"

    def _fill_edge_voices(self):
        lang = self.edge_lang.currentText()
        self.edge_voice.blockSignals(True)  # កុំឱ្យការបំពេញបញ្ជីសរសេរជាន់សំឡេងដែលបានរក្សាទុក
        self.edge_voice.clear()
        for v in self.edge_voices:
            if v["locale"] == lang:
                self.edge_voice.addItem(self._voice_label(v, lang + "-"), v["name"])
        self._select_data(self.edge_voice, self.settings.value("edge_voice"))
        self.edge_voice.blockSignals(False)
        self._fill_gender_voices()

    def _fill_gender_voices(self):
        engine = self.engine()
        if engine == "edge":
            lang = self.edge_lang.currentText()
            voices, prefix = [v for v in self.edge_voices if v["locale"] == lang], lang + "-"
        else:
            voices, prefix = backend.GEMINI_VOICES, ""
        for gender, combo in (("female", self.voice_female), ("male", self.voice_male)):
            combo.blockSignals(True)
            combo.clear()
            matching = [v for v in voices if v["gender"].lower() == gender] or voices
            for v in matching:
                combo.addItem(self._voice_label(v, prefix), v["name"])
            self._select_data(combo, self.settings.value(f"voice_{gender}_{engine}"))
            combo.blockSignals(False)

    @staticmethod
    def _select_data(combo, value):
        if value is not None:
            i = combo.findData(value)
            if i >= 0:
                combo.setCurrentIndex(i)

    def _update_engine(self):
        gemini = self.engine() == "gemini"
        self.edge_box.setVisible(not gemini)
        self.gemini_box.setVisible(gemini)
        self._fill_gender_voices()

    def voice_settings(self):
        """ការកំណត់ដូច payload របស់កំណែ web (សម្រាប់ backend._dub_setup)"""
        p = {"engine": self.engine(), "strip_parens": self.strip_parens.isChecked(),
             "auto_gender": self.auto_gender.isChecked(),
             "voice_female": self.voice_female.currentData(), "voice_male": self.voice_male.currentData(),
             "api_key": "" if self._client_mode() else self.api_key.text().strip()}
        if p["engine"] == "edge":
            p.update(voice=self.edge_voice.currentData() or "km-KH-SreymomNeural",
                     rate=self.rate[1].value(), pitch=self.pitch[1].value(), volume=self.volume[1].value())
        else:
            p.update(voice=self.gemini_voice.currentData(), model=self.gemini_model.currentText(),
                     style=self.gemini_style.text())
        return p

    def gemini_key(self):
        """Gemini (AIza...) ឬ Bayon Gateway (bayon_sk_...) — key ច្រើនបំបែកដោយ "," (app.gemini_post ប្តូរពេលមានបញ្ហា)"""
        if self._client_mode():  # អតិថិជន: គ្មាន key ផ្ទាល់ខ្លួន — License → Relay (key របស់ Admin)
            return self._preview_license or licensing.saved_key()
        own = backend.join_keys(self.api_key.text()) or os.environ.get("GEMINI_API_KEY", "")
        if not own and backend.ROUTER_DIRECT:  # Router ក្នុងកម្មវិធី — មិនត្រូវការ key → key និម្មិត
            return backend.DIRECT_KEY
        if own or not backend.RELAY_URL:
            return own
        # អតិថិជនគ្មាន key ផ្ទាល់ខ្លួន → License (AT1-…) → បកប្រែតាម Relay របស់ម្ចាស់ (key មិនដែលនៅលើកុំព្យូទ័រនេះ)
        return licensing.saved_key() if licensing.enabled() and not licensing.is_owner() else ""

    def _key_info_refresh(self):
        if hasattr(self, "simple_page"):  # key ប្តូរប្រភេទ (OpenAI ↔ Gemini) → បញ្ជី Model នៃផ្ទាំងផ្សេងៗប្តូរតាម
            self._sync_model_combos()
        status = backend.key_status(self.api_key.text())
        if len(status) <= 1 and not any(bad for _, bad in status):
            self.key_info.setVisible(False)
            return
        ok = sum(1 for _, bad in status if not bad)
        text = f"🔑 {len(status)} key · ប្រើបាន {ok}"
        if ok < len(status):
            text += f" · ⚠ មានបញ្ហា {len(status) - ok} (រំលងសិន)"
        self.key_info.setText(text)
        self.key_info.setVisible(True)

    _as_client = False     # Admin កំពុង "មើលជា Client" (វគ្គនេះប៉ុណ្ណោះ — មិនរក្សាទុក)
    _preview_license = ""  # License បណ្តោះអាសន្នសម្រាប់មើលជា Client (ក្នុង memory ប៉ុណ្ណោះ)

    def _client_mode(self):
        """កុំព្យូទ័រអតិថិជន (មាន License · មិនមែនម្ចាស់) ហើយមាន Relay → Admin ជាអ្នកផ្តល់ key"""
        return bool(backend.RELAY_URL) and licensing.enabled() and (self._as_client or not licensing.is_owner())

    def _toggle_client_view(self):
        """👁 Admin មើលជា Client ↔ ត្រឡប់ជា Admin — ប្តូរតែការបង្ហាញ និងផ្លូវបកប្រែ (ការកំណត់ដែលរក្សាទុកមិនប៉ះ)"""
        if not licensing.is_owner():
            return
        sp = self.simple_page
        if not self._as_client and not self._preview_license:
            try:  # License បណ្តោះអាសន្ន ដើម្បីឱ្យការបកប្រែទៅ Relay ដូច Client ពិត
                with open(licensing.PRIVATE_FILE, encoding="utf-8") as f:
                    self._preview_license = licensing.make_key(bytes.fromhex(f.read().strip()), "admin-preview")
            except (OSError, ValueError) as e:
                return QMessageBox.warning(self, "មើលជា Client", f"បង្កើត License សាកល្បងមិនបាន: {e}")
        self._as_client = not self._as_client
        backend.OPENAI_BASE_URL = "" if self._as_client else self.settings.value("openai_base_url", "")
        sp.btn_api.setVisible(not self._as_client)
        sp.btn_as_client.setText("↩ ត្រឡប់ជា Admin" if self._as_client else "👁 មើលជា Client")
        self._sync_model_combos()
        self._simple_key_state()
        self.studio_page._sync_models()

    def _perf_fill(self, refresh=False):
        """🖥 Spec កុំព្យូទ័រ + កម្រិតដែលណែនាំ (Auto = តាម Spec)"""
        sp = self.simple_page
        spec = perf.spec(refresh)
        rec = perf.recommend(spec)
        saved = self.settings.value("perf_level", "auto")
        sp.perf_level.blockSignals(True)
        sp.perf_level.clear()
        sp.perf_level.addItem(f"Auto — ណែនាំ: {perf.LABELS[rec]}", "auto")
        for lv, hint in (("low", "PC ខ្សោយ · លឿនបំផុត"), ("medium", "មធ្យម"), ("high", "PC ខ្លាំង · គុណភាពពេញ")):
            sp.perf_level.addItem(f"{perf.LABELS[lv]} — {hint}" + (" ★" if lv == rec else ""), lv)
        sp.perf_level.setCurrentIndex(max(0, sp.perf_level.findData(saved)))
        sp.perf_level.blockSignals(False)
        now = perf.apply(saved)
        sp.spec_info.setText(perf.describe(spec) + f"\nណែនាំ: {perf.LABELS[rec]} · កំពុងប្រើ: {perf.LABELS[now]}"
                             + ("\n🚀 PC ខ្សោយ: ⚡ ធ្វើលឿន បើកដោយស្វ័យប្រវត្តិ" if perf.default_fast(spec) else ""))

    def _perf_changed(self, _=None):
        mode = self.simple_page.perf_level.currentData() or "auto"
        self.settings.setValue("perf_level", mode)
        self._perf_fill()

    def _api_key_window(self):
        """🔑 window ដាច់ដោយឡែកសម្រាប់ Admin: key បកប្រែ (មួយបន្ទាត់មួយ) + Server ផ្ទាល់ខ្លួន"""
        if self._client_mode():
            return
        sp = self.simple_page
        dlg = QDialog(self)
        dlg.setWindowTitle("🔑 API Key (Admin)")
        dlg.resize(620, 420)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("key សម្រាប់បកប្រែ — មួយបន្ទាត់មួយ key (ប្រើ key ទី 1 មុន · មានបញ្ហា → key បន្ទាប់)"))
        edit = QPlainTextEdit("\n".join(backend.parse_keys(self.api_key.text())))
        edit.setPlaceholderText("sk-... (OpenAI)\nAIza... (Gemini)\nbayon_sk_... (Bayon)")
        v.addWidget(edit, 1)
        info = QLabel()
        info.setWordWrap(True)
        v.addWidget(info)
        v.addWidget(QLabel("Server ផ្ទាល់ខ្លួន (Base URL · ទុកទទេ = OpenAI / Bayon / Google)"))
        url = QLineEdit(sp.base_url.text())
        url.setPlaceholderText("http://100.x.x.x:5560/v1")
        v.addWidget(url)
        note = QLabel("ℹ key នេះប្រើតែលើកុំព្យូទ័រនេះ។ អតិថិជនបកប្រែតាម Relay — key របស់អតិថិជនដាក់ក្នុង Cloudflare (API_KEYS)។")
        note.setObjectName("hint")
        note.setWordWrap(True)
        v.addWidget(note)

        def kind(k):
            return "Bayon" if k.startswith("bayon_sk_") else "Gemini" if k.startswith("AIza") else "OpenAI" if k.startswith("sk-") else "Server"

        def refresh():
            rows = backend.key_status(edit.toPlainText())
            info.setText("\n".join(f"{n}. {backend.key_label(k)} — " + (f"⚠ {bad[:70]}" if bad else kind(k))
                                   for n, (k, bad) in enumerate(rows, 1)) or "គ្មាន key")
        edit.textChanged.connect(refresh)
        refresh()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        v.addWidget(buttons)
        if dlg.exec_() == QDialog.Accepted:
            sp.base_url.setText(url.text().strip())
            sp.key.setText(backend.join_keys(edit.toPlainText()))  # → self.api_key + ស្ថានភាព (តាម signal)
            self.settings.setValue("api_key", self.api_key.text())
            self._simple_key_state()

    def _edit_keys(self):
        """ប្រអប់ key ច្រើន — មួយបន្ទាត់មួយ key (key ទី 1 ប្រើមុន ហើយបន្ទាប់ជាបម្រុង)"""
        dlg = QDialog(self)
        dlg.setWindowTitle("🔑 API Key ច្រើន")
        dlg.resize(560, 360)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("ដាក់ Bayon / Gemini key មួយបន្ទាត់មួយ។ ប្រើ key ទី 1 មុន — បើ key អស់ quota, ផុតកំណត់ ឬខុស\n"
                           "កម្មវិធីប្តូរទៅ key បន្ទាប់ដោយស្វ័យប្រវត្តិ (paste ទាំងស្លាក \"API Key:\" ក៏បាន)។"))
        edit = QPlainTextEdit("\n".join(backend.parse_keys(self.api_key.text())))
        edit.setPlaceholderText("bayon_sk_...\nbayon_sk_...\nAIza...")
        v.addWidget(edit, 1)
        info = QLabel()
        info.setWordWrap(True)
        v.addWidget(info)

        def refresh():
            rows = backend.key_status(edit.toPlainText())
            info.setText("\n".join(f"{n}. {backend.key_label(k)} — "
                                   + (f"⚠ {bad[:70]}" if bad else ("Bayon" if k.startswith("bayon_sk_") else "Gemini"))
                                   for n, (k, bad) in enumerate(rows, 1)) or "គ្មាន key")
        edit.textChanged.connect(refresh)
        refresh()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        v.addWidget(buttons)
        if dlg.exec_() == QDialog.Accepted:
            self.api_key.setText(", ".join(backend.parse_keys(edit.toPlainText())))
            self.settings.setValue("api_key", self.api_key.text())

    # ================= busy / status / jobs =================
    def set_status(self, msg, error=False):
        self.status.setText(msg)
        self.status.setProperty("role", "error" if error else "")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def set_busy(self, busy, msg=None):
        self.busy = busy
        for b in self.run_buttons:
            b.setEnabled(not busy)
        if busy:
            self.warnings.hide()
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
        if msg:
            self.set_status(msg)

    def fail(self, msg):
        if "WinError 2" in msg and not ffmpeg_setup.available():
            msg = ffmpeg_setup.MISSING_MSG
        self.timer.stop()
        self.set_busy(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.set_status(f"កំហុស: {msg}", True)
        self.finish_stages(False, msg)
        if self.batch_active:  # Auto: Folder នេះបរាជ័យ → បន្ត Folder បន្ទាប់
            self._batch_failed(msg)
        elif getattr(self, "brand_active", False):  # Logo ប៉ុណ្ណោះ: វីដេអូនេះបរាជ័យ → បន្តវីដេអូបន្ទាប់
            self._brand_failed()
        elif getattr(self, "vsrt_active", False):  # វីដេអូ→SRT: រឿងនេះបរាជ័យ → បន្តរឿងបន្ទាប់
            self._vsrt_failed(msg)
        elif getattr(self, "srtq_active", False):  # SRT ច្រើនឯកសារ: ឯកសារនេះបរាជ័យ → បន្តឯកសារបន្ទាប់
            self._srtq_failed(msg)

    def set_result(self, path, msg, finish=True):
        """finish=False — ការងារបន្តទៅដំណាក់កាលបន្ទាប់ (ឧ. SRT → បង្កើតសំឡេង)"""
        if finish:
            self.finish_stages(True, os.path.basename(path) if path else "")
        self.progress.setFormat("%p%")
        self.last_result = path
        for b in (self.btn_open_last, self.btn_reveal_last):
            b.setEnabled(bool(path))
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.set_status(msg)
        self.refresh_files()

    def show_warnings(self, warnings):
        if warnings:
            shown = warnings[:15] + ([f"... និង {len(warnings) - 15} ទៀត"] if len(warnings) > 15 else [])
            self.warnings.setText("\n".join(shown))
            self.warnings.show()

    def _start_worker(self, worker):
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
        worker.start()

    def run_sync(self, fn, msg, on_done):
        """ដំណើរការ fn នៅ background ជាមួយ progress bar មិនកំណត់"""
        self.set_busy(True, msg)
        self.progress.setRange(0, 0)
        worker = Worker(fn)

        def ok(result):
            self.set_busy(False)
            self.progress.setRange(0, 100)
            try:
                on_done(result)
            except Exception as e:  # noqa: BLE001
                self.fail(str(e))
        worker.done.connect(ok)
        worker.failed.connect(self.fail)
        self._start_worker(worker)

    def watch_job(self, job_id, label, on_done, stage_of=None, unit=None):
        """តាមដាន job របស់ backend (srt_dub.jobs) រហូតដល់ចប់។
        stage_of(s) → ឈ្មោះដំណាក់កាលបច្ចុប្បន្ន, unit → បង្ហាញ "done/total unit" លើ progress bar (None = %)"""
        self._job = (job_id, label, on_done, stage_of, unit)
        self.progress.setRange(0, 100)
        self.timer.start(400)

    def _poll_job(self):
        job_id, label, on_done, stage_of, unit = self._job
        s = srt_dub.jobs.get(job_id)
        if s is None:
            return self.fail("រកមិនឃើញការងារ")
        if stage_of:
            self.enter_stage(stage_of(s))
        if s["status"] in ("mixing", "merging"):  # មិនដឹងភាគរយ → progress bar រត់ទៅមក
            self.progress.setRange(0, 0)
        elif s["status"] == "separating":
            self.progress.setRange(0, 100)
            self.progress.setValue(int(s.get("stage_pct", 0)))
            self.progress.setFormat("🎤 លុបការនិយាយ %p%")
        elif s["status"] == "video":
            self.progress.setRange(0, 100)
            self.progress.setValue(int(s.get("stage_pct", 0)))
            self.progress.setFormat("វីដេអូ %p%")
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(100 * s["done"] / max(s["total"], 1)))
            self.progress.setFormat(f"{s['done']}/{s['total']} {unit} · %p%" if unit else "%p%")
        if s["status"] == "error":
            self.show_warnings(s.get("warnings"))
            return self.fail(s["error"])
        if s["status"] == "done":
            self.timer.stop()
            self.set_busy(False)
            self.progress.setRange(0, 100)
            self.show_warnings(s.get("warnings"))
            if s.get("warnings"):
                self._log(f"   ⚠ ការព្រមាន {len(s['warnings'])}")
            try:
                on_done(s)
            except Exception as e:  # noqa: BLE001
                self.fail(str(e))
            return
        self.set_status({"separating": s.get("sep_msg") or "កំពុងលុបការនិយាយ...",
                         "mixing": "កំពុងដាក់សំឡេងតាមពេលវេលា...",
                         "merging": "សំឡេងរួចរាល់ — កំពុងរង់ចាំ Merge វីដេអូចប់...",
                         "video": "កំពុងដំណើរការវីដេអូ (Logo / Ads / កាត់ជាផ្នែក)..." if self.brand_active else
                         "កំពុងដាក់សំឡេងចូលវីដេអូ និងកាត់ជាផ្នែកៗ..."}.get(s["status"]) or label(s))

    def _check_ffmpeg(self):
        if ffmpeg_setup.available():
            return True
        self.offer_ffmpeg()
        return False

    def _health_check(self):
        """🩺 ចុចពិនិត្យថាប្រើបាន — key, Edge TTS, ffmpeg, GPU, Whisper, Google Drive, ថត Output"""
        sp = self.simple_page
        gd = (sp.gd_url.text().strip(), sp.gd_secret.text()) if sp.gd_url.text().strip() and sp.gd_secret.text() \
            else None
        model = (sp.model.currentData() if self._uses_router() else None) or ""  # សាក model ដែលជ្រើស (ឧ. Hydrogen)
        checks = health_check.build(backend.parse_keys(self.gemini_key()), sp.voice.currentData(), gd, OUTPUT_DIR,
                                    model)
        dlg = health_check.CheckDialog(self, checks)
        dlg.setStyleSheet(sp.styleSheet())
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.show()

    # ================= 🛠 រៀបចំកុំព្យូទ័រពេលបើកលើកដំបូង =================

    def _first_run(self):
        """🚀 បើកលើកដំបូង: window ពិនិត្យឯកសារ → ដំឡើង → Health check (ប្រើបានតែពេល OK) → មេរៀនសម្រាប់ Client"""
        if self.settings.value("first_run_ok", "") == first_run.VERSION:
            self._first_setup()  # លើកក្រោយៗ: ពិនិត្យស្ងាត់ៗ ដំឡើងតែអ្វីដែលខ្វះ
            return self._maybe_tutorial()
        sp = self.simple_page
        asr, novocal = sp.asr.currentData(), sp.novocal.isChecked() or (sp.clean_voice.isChecked() and not perf.fast())
        keys, voice = backend.parse_keys(self.gemini_key()), sp.voice.currentData()  # អានក្នុង thread UI
        dlg = first_run.FirstRunDialog(
            self, asr, novocal, lambda: health_check.build(keys, voice, None, OUTPUT_DIR),
            owner=licensing.is_owner(), on_progress=lambda f: self.sysbar.set_download(f, "🚀 កំពុងរៀបចំកម្មវិធី"))
        dlg.setStyleSheet(sp.styleSheet())
        self._file_log("first run: setup window")
        if dlg.exec_() != QDialog.Accepted:
            self._file_log("first run: not finished → exit")
            return self.close()
        self.settings.setValue("first_run_ok", first_run.VERSION)
        self._file_log("first run: ok")
        self._gpu_check()  # ffmpeg / CUDA ទើបមាន → រក encoder ឡើងវិញ
        self._ov_timer.start(50)
        self._maybe_tutorial()

    def _maybe_tutorial(self):
        """Client ចូលលើកដំបូង → មេរៀន overlay (Admin: ម៉ឺនុយ 📖 មេរៀន)"""
        if self._client_mode() and not tutorial.done():
            QTimer.singleShot(700, lambda: tutorial.start(self))

    def _first_setup(self):
        """ពិនិត្យនៅខាងក្រោយ (nvidia-smi ចំណាយពេល) → ខ្វះអ្វី = បង្ហាញបញ្ជី ហើយដំឡើងម្តងមួយៗ"""
        sp = self.simple_page
        asr, novocal = sp.asr.currentData(), sp.novocal.isChecked() or (sp.clean_voice.isChecked() and not perf.fast())
        worker = Worker(lambda: setup_check.plan(asr, novocal))
        worker.done.connect(self._setup_show)
        worker.failed.connect(lambda e: (self._file_log(f"setup check: {e[-200:]}"), self.offer_ffmpeg(startup=True)))
        self._start_worker(worker)

    def _setup_show(self, steps):
        if not steps or self.busy:
            return
        self._log("🛠 រៀបចំកុំព្យូទ័រ: " + " · ".join(s.title for s in steps))
        self.set_busy(True)
        self.simple_page.headline.setText("🛠 កំពុងរៀបចំកុំព្យូទ័រ (ម្តងគត់)...")
        self.setup_dlg = setup_check.SetupDialog(self, steps, self._setup_done)
        self.setup_dlg.setStyleSheet(self.simple_page.styleSheet())
        self.setup_dlg.show()
        self._setup_timer = QTimer(self)
        self._setup_timer.timeout.connect(lambda: self.sysbar.set_download(*(self.setup_dlg.progress() or (None,))))
        self._setup_timer.start(300)

    def _setup_done(self, ok):
        self._setup_timer.stop()
        self.sysbar.set_download(None)
        self.set_busy(False)
        for st in self.setup_dlg.steps:
            line = f"🛠 {st.title}: {'✓' if st.state == 'ok' else '✕ ' + st.detail}"
            self._log(line)
            self._file_log(line)
        self._gpu_check()  # ffmpeg / CUDA ទើបមាន → រក encoder និងស្ថានភាព GPU ឡើងវិញ
        self._ov_timer.start(50)
        self.simple_page.headline.setText("✅ កុំព្យូទ័ររួចរាល់ — ទម្លាក់ Folder រឿង ហើយចុច ▶" if ok else
                                          "⚠ ដំឡើងខ្លះមិនបាន — ពិនិត្យអ៊ីនធឺណិត (នឹងសាកម្តងទៀតពេលបើកលើកក្រោយ)")

    def offer_ffmpeg(self, startup=False):
        """ffmpeg មិនទាន់មាន → ទាញយកដោយស្វ័យប្រវត្តិ (~115MB, ម្តងគត់) មិនសួរ — គ្មាន ffmpeg កម្មវិធីធ្វើអ្វីមិនបាន
        វឌ្ឍនភាព: របារខាងក្រោម + អេក្រង់ LCD កណ្តាល · បរាជ័យ (គ្មានអ៊ីនធឺណិត) → សាកម្តងទៀតពេលចុចប៊ូតុងបន្ទាប់"""
        sp = self.simple_page
        if ffmpeg_setup.available():
            return
        if getattr(self, "_ff_downloading", False):
            if not startup:
                sp.headline.setText("⏳ កំពុងទាញយក ffmpeg — សូមរង់ចាំបន្តិច រួចចុចម្តងទៀត")
            return
        if self.busy:
            return
        self._ff_downloading = True
        self._ff_prog = [0, 0]
        self.set_busy(True)
        sp.headline.setText("⬇ កំពុងទាញយក ffmpeg (ម្តងគត់)...")
        self._log("⬇ មិនទាន់មាន ffmpeg — កំពុងទាញយកដោយស្វ័យប្រវត្តិ (~115 MB)")
        poll = QTimer(self)

        def tick():
            done, total = self._ff_prog
            if total:
                size = f"{done / 2 ** 20:,.0f}/{total / 2 ** 20:,.0f} MB"
                self.sysbar.set_download(done / total, f"⬇ ffmpeg  {size}")
                sp.headline.setText(f"⬇ ទាញយក ffmpeg (ម្តងគត់) {done * 100 / total:.0f}% · {size}")
            else:
                self.sysbar.set_download(-1, "⬇ ffmpeg — កំពុងភ្ជាប់...")

        poll.timeout.connect(tick)
        poll.start(300)

        def finish(ok, msg):
            poll.stop()
            self._ff_downloading = False
            self.sysbar.set_download(None)
            self.set_busy(False)
            if ok:
                self._gpu_check()  # ffmpeg ទើបមាន → រក GPU encoder (NVENC/QSV/AMF) ឡើងវិញ
                sp.headline.setText("✓ បានដំឡើង ffmpeg — អាចប្រើកម្មវិធីបានហើយ")
                self._log("✓ បានដំឡើង ffmpeg")
                self._ov_timer.start(50)
            else:
                err = msg.strip().splitlines()[-1][:160] if msg.strip() else ""
                sp.headline.setText("✕ ទាញយក ffmpeg មិនបាន — ពិនិត្យអ៊ីនធឺណិត ហើយចុច ▶ ម្តងទៀត")
                self._log(f"✕ ទាញយក ffmpeg មិនបាន: {err}")
                self._file_log(f"✕ ffmpeg download: {err}")

        def progress(done, total):
            self._ff_prog = [done, total]

        worker = Worker(lambda: ffmpeg_setup.download(progress))
        worker.done.connect(lambda _: finish(True, ""))
        worker.failed.connect(lambda e: finish(False, e))
        self._start_worker(worker)

    # ================= actions =================
    def run_text(self):
        if self.busy:
            return
        text = self.text_edit.toPlainText().strip()
        if self.strip_parens.isChecked():
            text = backend.strip_parens(text)
        if not text:
            return self.set_status("សូមបញ្ចូលអត្ថបទ", True)
        p = self.voice_settings()
        if p["engine"] == "edge":
            fn = lambda: backend.edge_tts_generate(text, p["voice"], p["rate"], p["pitch"], p["volume"])  # noqa: E731
        else:
            key = self.gemini_key()
            if not key:
                return self.set_status("សូមបញ្ចូល Gemini API Key", True)
            fn = lambda: backend.gemini_tts_generate(text, key, p["model"], p["voice"], p["style"])  # noqa: E731
        t0 = time.time()
        stage = f"បង្កើតសំឡេង ({'Edge' if p['engine'] == 'edge' else 'Gemini'} · {len(text)} តួអក្សរ)"
        self.begin_stages("អត្ថបទ → សំឡេង", [stage])
        self.enter_stage(stage)
        self.run_sync(fn, "កំពុងបង្កើតសំឡេង...",
                      lambda name: self.set_result(os.path.join(OUTPUT_DIR, name),
                                                   f"រួចរាល់ ({time.time() - t0:.1f}s) — {name}"))

    # ---- SRT ----
    def load_srt_file(self, path):
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                cues = srt_dub.parse_srt(f.read())
        except OSError as e:
            return self.set_status(f"មិនអាចបើក SRT: {e}", True)
        if not cues:
            return self.set_status("មិនមាន subtitle ក្នុងឯកសារនេះទេ", True)
        self.set_cues(cues)
        self.set_status(f"{len(cues)} បន្ទាត់ · {fmt_ms(cues[-1]['end'])}")

    def set_cues(self, cues):
        self.cues = [dict(c, gender=c.get("gender") if c.get("gender") in GENDER_KM else None) for c in cues]
        t = self.cue_table
        t.blockSignals(True)
        t.setRowCount(len(self.cues))
        for r, c in enumerate(self.cues):
            items = [QTableWidgetItem(str(c.get("index", r + 1))), QTableWidgetItem(fmt_ms(c["start"])),
                     QTableWidgetItem(), QTableWidgetItem(c["text"]),
                     QTableWidgetItem(c["original"] if c.get("original") not in (None, c["text"]) else "")]
            for col, item in enumerate(items):
                if col != 3:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                t.setItem(r, col, item)
            self._paint_gender(r)
        t.blockSignals(False)
        self._update_cue_info()

    def _paint_gender(self, row):
        g = self.cues[row].get("gender")
        item = self.cue_table.item(row, 2)
        item.setText(GENDER_KM.get(g or "", "—"))
        item.setForeground(QColor(theme.C.get(g or "", theme.C["muted"])))

    def _cycle_gender(self, row, col):
        if col != 2:
            return
        order = [None, "female", "male"]
        self.cues[row]["gender"] = order[(order.index(self.cues[row].get("gender")) + 1) % 3]
        self.cue_table.blockSignals(True)
        self._paint_gender(row)
        self.cue_table.blockSignals(False)
        self._update_cue_info()

    def _cue_edited(self, item):
        if item.column() == 3 and item.row() < len(self.cues):
            self.cues[item.row()]["text"] = item.text().strip()

    def _update_cue_info(self):
        f = sum(c.get("gender") == "female" for c in self.cues)
        m = sum(c.get("gender") == "male" for c in self.cues)
        self.cue_info.setText(f"{len(self.cues)} បន្ទាត់ · ស្រី {f} · ប្រុស {m} · មិនស្គាល់ {len(self.cues) - f - m} "
                              "— ចុចពីរដងលើ 'ភេទ' ដើម្បីប្តូរ · អាចកែអត្ថបទបាន")

    def save_srt(self):
        if not self.cues:
            return self.set_status("មិនមាន subtitle", True)
        base = os.path.splitext(os.path.basename(self.srt_path.text()))[0] or "subtitle"
        path, _ = QFileDialog.getSaveFileName(self, "រក្សាទុក SRT", os.path.join(OUTPUT_DIR, f"{base}_edited.srt"),
                                              "SRT (*.srt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(cues_to_srt(self.cues))
            self.srt_path.setText(path)
            self.set_result(path, f"បានរក្សាទុក {os.path.basename(path)}")

    # ឈ្មោះដំណាក់កាលនៃការបង្កើតសំឡេងពី SRT
    S_TTS, S_MIX, S_MIX_SAVE = "បង្កើតសំឡេង", "តម្រឹមពេលវេលា", "តម្រឹមពេលវេលា & រក្សាទុក"

    def dub_stages(self, with_video):
        if not with_video:
            return [self.S_TTS, self.S_MIX_SAVE]
        video = "ដាក់ចូលវីដេអូ" + (" + Logo" if self.overlays() else "") + (" + Ads" if self.ads_spec() else "")
        return [self.S_TTS, self.S_MIX, video + (" & កាត់ជាផ្នែក" if self.part_minutes.value() else "")]

    def _dub_args(self, cues):
        """arguments សម្រាប់ srt_dub.start_job ពីការកំណត់បច្ចុប្បន្ន (raise backend.BadRequest)"""
        p = self.voice_settings()
        p.update(cues=[dict(c) for c in cues if c["text"]], fit=self.fit.isChecked(),
                 max_speed=self.max_speed.value(), format=self.audio_format.currentText(),
                 workers=self.workers.value())
        p["auto_gender"] = p["auto_gender"] and any(c.get("gender") for c in cues)
        if p["engine"] == "gemini" and not p["api_key"]:
            p["api_key"] = self.gemini_key()
        return backend._dub_setup(p)

    def _sync_orig_controls(self):
        """លុបតែការនិយាយ → ភ្លេងឮពេញ (Mute / កម្រិតសំឡេងដើម មិនប្រើ)"""
        novocal = self.orig_novocal.isChecked()
        self.orig_mute.setEnabled(not novocal)
        self.orig_volume.setEnabled(not novocal and not self.orig_mute.isChecked())
        self.orig_duck.setEnabled(novocal or not self.orig_mute.isChecked())  # Mute → គ្មានភ្លេងឲ្យបន្ថយ

    def _orig_level(self):
        """(កម្រិតសំឡេងដើម, លុបការនិយាយ?)"""
        if self.orig_novocal.isChecked():
            return 1.0, True
        return (0.0 if self.orig_mute.isChecked() else self.orig_volume.value() / 100), False

    def _need_novocal(self, wanted, then):
        """ត្រូវការ Demucs តែមិនទាន់ដំឡើង → សួរ ហើយដំឡើង (then() ពេលរួច) · True = អាចបន្តភ្លាម"""
        if not wanted or vocal_remove.installed():
            return True
        if QMessageBox.question(self, "ដំឡើងមុខងារលុបការនិយាយ",
                                "លុបសំឡេងនិយាយ (រក្សាភ្លេង) ត្រូវដំឡើង Demucs ម្តង (~100 MB, + PyTorch បើមិនទាន់មាន)។\n"
                                "Model (~85 MB) ទាញយកពេលប្រើលើកដំបូង។\n\nដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
            return False
        last = {"line": ""}
        self.begin_stages("ដំឡើង Demucs", ["ដំឡើង Demucs"])
        self.enter_stage("ដំឡើង Demucs")
        poll = QTimer(self)
        poll.timeout.connect(lambda: self.busy and self.set_status(f"កំពុងដំឡើង Demucs... {last['line'][:90]}"))
        poll.start(500)

        def done(_):
            poll.stop()
            self.set_result(None, "✓ ដំឡើង Demucs រួចរាល់")
            then()
        self.run_sync(lambda: vocal_remove.install(lambda line: last.__setitem__("line", line)),
                      "កំពុងដំឡើង Demucs...", done)
        return False

    def _start_video_dub(self, args, video, name_base, stages, on_done):
        """បង្កើតសំឡេង → ដាក់ចូលវីដេអូ → កាត់ជាផ្នែក (stages = ឈ្មោះ 3 ដំណាក់កាល)"""
        orig, novocal = self._orig_level()
        duck = self.orig_duck.currentIndex() if orig > 0 else 0
        part_sec = self.part_minutes.value() * 60
        overlays = self.overlays()
        for prefix, c in self.ov.items():
            if c["on"].isChecked() and not os.path.isfile(c["path"].text().strip()):
                self._log(f"   ⚠ {'Lower third' if prefix == 'lt' else 'Logo 2' if prefix == 'lg2' else 'Logo'}: រកមិនឃើញឯកសារ — រំលង")
        if overlays:
            self._log(f"   🏷 {len(overlays)} Logo/Lower third — encode ដោយ {overlay.pick_encoder()}")
        ads = self.ads_spec()
        if ads:
            self._log(f"   📢 Ads: {ads_mod.describe(ads)}"
                      f" · {'ផ្នែកនីមួយៗ' if ads['per_part'] else 'វីដេអូទាំងមូល'}")

        keep_full = part_sec > 0 and self.keep_full.isChecked()
        sep = {"dir": tempfile.mkdtemp(prefix="novocal_")} if novocal else {}
        if novocal:
            self._log("   🎤 លុបការនិយាយដើម (រក្សាភ្លេង & សូរ)")
            if not callable(video):  # វីដេអូមានរួច → លុបការនិយាយស្របពេលជាមួយការបង្កើតសំឡេង
                sep["job"] = vocal_remove.start_job(video, os.path.join(sep["dir"], "bg.flac"))

        def post(job, pcm):
            # video អាចជា function ដែលរង់ចាំ Merge (Auto: Merge ស្របពេលជាមួយការបង្កើតសំឡេង)
            src = video(job) if callable(video) else video
            try:
                bg = video_dub.separate_vocals(src, os.path.join(sep["dir"], "bg.flac"), job, sep.get("job")) \
                    if novocal else None
                job["folder"], job["parts"] = video_dub.mix_and_split(
                    src, pcm, args["cues"], OUTPUT_DIR, name_base, orig, part_sec, job, overlays, ads, keep_full,
                    bg_audio=bg, duck=duck)
            finally:
                if sep:
                    shutil.rmtree(sep["dir"], ignore_errors=True)

        def done(s):
            if s.get("full"):
                self._log(f"   🎞 វីដេអូពេញ: {out_label()}/{s['full']}")
            on_done(s)

        job = srt_dub.start_job(**args, post=post)
        self.enter_stage(stages[0])
        self.set_busy(True, "កំពុងចាប់ផ្តើម...")
        self.watch_job(job, lambda s: f"កំពុងបង្កើតសំឡេង {s['done']}/{s['total']} បន្ទាត់...", done,
                       lambda s: {"running": stages[0], "mixing": stages[1]}.get(s["status"], stages[2]), "បន្ទាត់")

    def run_srt(self, chained=False):
        """chained=True — បន្តពី "សំឡេង → SRT" (ដំណាក់កាលត្រូវបានកំណត់រួចហើយ)"""
        chained = chained is True  # ប៊ូតុងផ្ញើ checked=False មក
        error = self.fail if chained else (lambda m: self.set_status(m, True))
        if self.busy or not self._check_ffmpeg():
            return
        if self.video_path.text().strip() or self.srtq_rows:
            if not self._need_novocal(self.orig_novocal.isChecked(), lambda: self.run_srt(chained)):
                return
        if self.srtq_rows and not chained:  # មានបញ្ជីច្រើនឯកសារ → ធ្វើបញ្ជីនោះ
            return self.run_srtq()
        if not self.cues:
            return error("សូមជ្រើសរើសឯកសារ .srt")
        try:
            args = self._dub_args(self.cues)
        except backend.BadRequest as e:
            return error(str(e))

        video = self.video_path.text().strip()
        t0 = time.time()
        stages = self.dub_stages(bool(video))
        engine = "Edge" if self.engine() == "edge" else "Gemini"
        if not video:
            if not chained:
                self.begin_stages(f"SRT → សំឡេង ({engine} · {len(args['cues'])} បន្ទាត់)", stages)
            job = srt_dub.start_job(**args)
            self.enter_stage(stages[0])
            self.set_busy(True, "កំពុងចាប់ផ្តើម...")
            self.watch_job(job, lambda s: f"កំពុងបង្កើតសំឡេង {s['done']}/{s['total']} បន្ទាត់...",
                           lambda s: self.set_result(os.path.join(OUTPUT_DIR, s["file"]),
                                                     f"រួចរាល់ {s['total']} បន្ទាត់ ({time.time() - t0:.1f}s) — {s['file']}"),
                           lambda s: stages[0] if s["status"] == "running" else stages[1], "បន្ទាត់")
            return

        try:
            video_dub.probe(video)
        except Exception as e:  # noqa: BLE001
            return error(f"មិនអាចអានវីដេអូ: {e}")
        if not chained and not self.confirm_overlays(video):
            return
        if not chained:
            self.begin_stages(f"SRT → វីដេអូ ({engine} · {len(args['cues'])} បន្ទាត់ · {os.path.basename(video)})",
                              stages)
        base = backend.safe_name(os.path.splitext(os.path.basename(video))[0]) or "video"

        def done(s):
            folder = os.path.join(OUTPUT_DIR, s["folder"])
            first = os.path.join(OUTPUT_DIR, s["parts"][0]["path"]) if s["parts"] else folder
            self.set_result(first if len(s["parts"]) == 1 else folder,
                            f"រួចរាល់ — {len(s['parts'])} ផ្នែក ({time.time() - t0:.1f}s) — {out_label()}/{s['folder']}")

        self._start_video_dub(args, video, f"{base}_dub_{time.strftime('%Y%m%d_%H%M%S')}", stages, done)

    # ---- SRT ច្រើនឯកសារ (ម្តងមួយៗ) ----
    @staticmethod
    def _pair_srt_videos(paths):
        """ផ្គូផ្គង .srt ↔ វីដេអូ តាមឈ្មោះ: EP01.srt ↔ EP01.mp4, EP01_km.srt ↔ EP01.mp4 (EP1 មិនចាប់ EP10)
        → [(srt|None, video|None)] — srt គ្មានវីដេអូ = បង្កើតតែសំឡេង"""
        srts = sorted({os.path.normpath(p) for p in paths if p.lower().endswith(".srt") and not os.path.basename(p).startswith("._")},
                      key=lambda p: natural_key(os.path.basename(p)))
        videos = sorted({os.path.normpath(p) for p in paths if os.path.splitext(p)[1].lower() in VIDEO_EXT and not os.path.basename(p).startswith("._")},
                        key=lambda p: natural_key(os.path.basename(p)))
        key = lambda p: os.path.splitext(os.path.basename(p))[0].strip().lower()  # noqa: E731
        free, pairs = list(videos), []
        for srt in srts:
            k, match = key(srt), None
            for v in sorted(free, key=lambda v: -len(key(v))):  # ឈ្មោះវែងជាងមុន (EP10 មុន EP1)
                kv = key(v)
                if k == kv or (k.startswith(kv) and not k[len(kv)].isalnum()) or \
                        (kv.startswith(k) and not kv[len(k)].isalnum()):
                    match = v
                    break
            if match:
                free.remove(match)
            pairs.append([srt, match])
        lone = [p for p in pairs if not p[1]]
        if len(lone) == 1 and len(free) == 1:  # SRT មួយ + វីដេអូមួយ ឈ្មោះខុសគ្នា → ផ្គូគ្នា
            lone[0][1] = free.pop()
        return [tuple(p) for p in pairs] + [(None, v) for v in free]

    def _srtq_add(self, paths):
        if self.srtq_active:
            return
        known = {(r["srt"], r["video"]) for r in self.srtq_rows}
        added = 0
        for srt, video in self._pair_srt_videos(paths):
            if (srt, video) not in known:
                self.srtq_rows.append({"srt": srt, "video": video, "status": "waiting", "msg": ""})
                added += 1
        self._srtq_render()
        self.set_status(f"បានបន្ថែម {added} ឯកសារ" if added else "គ្មាន .srt ឬវីដេអូថ្មី", not added)

    def _srtq_add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "ជ្រើស .srt និងវីដេអូច្រើន (Ctrl / Shift)",
                                                os.path.dirname(self.srt_path.text()),
                                                f"SRT + វីដេអូ (*.srt {' '.join('*' + e for e in sorted(VIDEO_EXT))})"
                                                ";;ឯកសារទាំងអស់ (*)")
        if paths:
            self._srtq_add(paths)

    def _srtq_add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "ជ្រើស Folder ដែលមាន .srt និងវីដេអូ")
        if folder:
            self._srtq_add([os.path.join(folder, f) for f in os.listdir(folder)
                            if os.path.isfile(os.path.join(folder, f))])

    def _srtq_remove(self):
        if self.srtq_active:
            return
        for r in sorted({i.row() for i in self.srtq_table.selectedIndexes()}, reverse=True):
            del self.srtq_rows[r]
        self._srtq_render()

    def _srtq_clear(self):
        if not self.srtq_active:
            self.srtq_rows = []
            self._srtq_render()

    def _srtq_open(self, r, _col):
        """ចុចពីរដង → បើក SRT នោះក្នុងតារាងខាងក្រោម (មើល/កែ)"""
        row = self.srtq_rows[r]
        if row["srt"] and not self.srtq_active:
            self.srt_path.setText(row["srt"])
            self.load_srt_file(row["srt"])
            self.video_path.setText(row["video"] or "")

    def _srtq_render(self):
        t = self.srtq_table
        checked = [t.item(r, 0).checkState() == Qt.Checked if t.item(r, 0) else True for r in range(t.rowCount())]
        t.setRowCount(len(self.srtq_rows))
        for r, row in enumerate(self.srtq_rows):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on.setCheckState(Qt.Checked if (checked[r] if r < len(checked) else True) else Qt.Unchecked)
            text, color = self._STATUS[row["status"]]
            items = [on, QTableWidgetItem(os.path.basename(row["srt"]) if row["srt"] else "⚠ គ្មាន SRT"),
                     QTableWidgetItem(os.path.basename(row["video"]) if row["video"] else "— (បង្កើតតែសំឡេង)"),
                     QTableWidgetItem(f"{text} {row['msg']}".strip())]
            items[1].setToolTip(row["srt"] or "")
            items[2].setToolTip(row["video"] or "")
            if not row["srt"]:
                items[1].setForeground(QColor(theme.C["warn"]))
            if not row["video"]:
                items[2].setForeground(QColor(theme.C["muted"]))
            items[3].setForeground(QColor(theme.C[color]))
            items[3].setToolTip(row["msg"])
            for col, item in enumerate(items):
                t.setItem(r, col, item)
        t.setVisible(bool(self.srtq_rows))
        for b in self.srtq_tools:
            b.setVisible(bool(self.srtq_rows))
        n = len(self.srtq_rows)
        if n:
            done = sum(r["status"] == "done" for r in self.srtq_rows)
            failed = sum(r["status"] == "failed" for r in self.srtq_rows)
            self.srtq_summary.setText(f"{n} ឯកសារ · ✓ {done} · ✕ {failed} · ចុចពីរដងដើម្បីមើល/កែ")
            self.btn_srt_run.setText(f"🔊 ធ្វើទាំងអស់ ({n}) ម្តងមួយៗ")
        else:
            self.srtq_summary.setText("ផ្គូផ្គងតាមឈ្មោះ: EP01.srt ↔ EP01.mp4")
            self.btn_srt_run.setText("🔊 បង្កើតសំឡេង / ដាក់ចូលវីដេអូ")

    def run_srtq(self):
        if self.busy or self.srtq_active or not self._check_ffmpeg():
            return
        t, queue = self.srtq_table, []
        for r, row in enumerate(self.srtq_rows):
            if t.item(r, 0).checkState() != Qt.Checked:
                continue
            if not row["srt"] or not os.path.isfile(row["srt"]):
                row.update(status="skipped", msg="គ្មាន SRT")
                continue
            if row["video"] and not os.path.isfile(row["video"]):
                row.update(status="skipped", msg="រកមិនឃើញវីដេអូ")
                continue
            row.update(status="waiting", msg="")
            queue.append(r)
        self._srtq_render()
        if not queue:
            return self.set_status("គ្មានឯកសារដែលត្រៀមរួច (ត្រូវមាន .srt)", True)
        try:  # ពិនិត្យការកំណត់សំឡេង (API key ...) មុនចាប់ផ្តើម
            self._dub_args([{"index": 1, "start": 0, "end": 1000, "text": "ក"}])
        except backend.BadRequest as e:
            return self.set_status(str(e), True)
        videos = [(os.path.basename(self.srtq_rows[r]["video"]), self.srtq_rows[r]["video"])
                  for r in queue if self.srtq_rows[r]["video"]]
        if videos and not self.confirm_overlays(videos):
            return
        self.srtq_queue, self.srtq_total, self.srtq_done = queue, len(queue), 0
        self.srtq_active, self.srtq_stop = True, False
        self.btn_srtq_stop.setEnabled(True)
        self.btn_srtq_stop.show()
        self.srtq_t0 = time.time()
        self._log(f"🎬 SRT ច្រើនឯកសារ — {len(queue)} ឯកសារ (ម្តងមួយៗ)")
        self._srtq_next()

    def _srtq_next(self):
        if self.srtq_stop or not self.srtq_queue:
            return self._srtq_finish()
        r = self.srtq_cur = self.srtq_queue.pop(0)
        row = self.srtq_rows[r]
        row.update(status="running", msg="")
        self._srtq_render()
        self.srtq_table.scrollToItem(self.srtq_table.item(r, 0))
        srt, video = row["srt"], row["video"]
        name = os.path.basename(video or srt)
        n = self.srtq_total - len(self.srtq_queue)
        t0 = time.time()
        stages = self.dub_stages(bool(video))
        self.begin_stages(f"🎬 {n}/{self.srtq_total}: {name}", stages)
        try:
            with open(srt, encoding="utf-8-sig", errors="replace") as f:
                cues = srt_dub.parse_srt(f.read())
            if not cues:
                raise RuntimeError("SRT គ្មាន subtitle")
            args = self._dub_args(cues)
            if video:
                video_dub.probe(video)
        except Exception as e:  # noqa: BLE001
            return self.fail(str(e))
        self._log(f"🎬 {n}/{self.srtq_total}: {os.path.basename(srt)}" +
                  (f" + {os.path.basename(video)}" if video else "") + f" · {len(args['cues'])} បន្ទាត់")
        base = backend.safe_name(os.path.splitext(name)[0]) or "video"

        def done(s):
            self.srtq_done += 1
            if video:
                path = os.path.join(OUTPUT_DIR, s["folder"])
                msg = f"{len(s['parts'])} ផ្នែក → {out_label()}/{s['folder']}"
            else:
                path = os.path.join(OUTPUT_DIR, s["file"])
                msg = f"→ {s['file']}"
            row.update(status="done", msg=f"{msg} ({fmt_dur(time.time() - t0)})")
            self._srtq_render()
            self.set_result(path, f"{name}: រួចរាល់ {msg}")
            QTimer.singleShot(200, self._srtq_next)

        if video:
            return self._start_video_dub(args, video, f"{base}_dub_{time.strftime('%Y%m%d_%H%M%S')}", stages, done)
        job = srt_dub.start_job(**args)
        self.enter_stage(stages[0])
        self.set_busy(True, "កំពុងចាប់ផ្តើម...")
        self.watch_job(job, lambda s: f"{name}: កំពុងបង្កើតសំឡេង {s['done']}/{s['total']} បន្ទាត់...", done,
                       lambda s: stages[0] if s["status"] == "running" else stages[1], "បន្ទាត់")

    def _srtq_failed(self, msg):
        """ហៅពី fail() — ឯកសារនេះបរាជ័យ → បន្តឯកសារបន្ទាប់"""
        if self.srtq_cur is not None:
            self.srtq_rows[self.srtq_cur].update(status="failed", msg=msg)
            self._srtq_render()
        QTimer.singleShot(200, self._srtq_next)

    def _srtq_request_stop(self):
        self.srtq_stop = True
        self.btn_srtq_stop.setEnabled(False)
        self.set_status("នឹងបញ្ឈប់បន្ទាប់ពីឯកសារនេះចប់")

    def _srtq_finish(self):
        self.srtq_active, self.srtq_cur = False, None
        self.btn_srtq_stop.hide()
        left = sum(r["status"] == "waiting" for r in self.srtq_rows)
        failed = sum(r["status"] == "failed" for r in self.srtq_rows)
        msg = (f"🎬 ចប់ — ✓ {self.srtq_done}/{self.srtq_total}" + (f" · ✕ {failed}" if failed else "") +
               (f" · បញ្ឈប់ (នៅសល់ {left})" if left else "") + f" · សរុប {fmt_dur(time.time() - self.srtq_t0)}")
        self._log(msg)
        self.set_status(msg, self.srtq_done < self.srtq_total)
        self._srtq_render()

    # ---- សំឡេង → SRT ----
    def run_stt(self):
        if self.busy or not self._check_ffmpeg():
            return
        src = self.stt_path.text().strip()
        if not os.path.isfile(src):
            return self.set_status("សូមជ្រើសរើសឯកសារសំឡេង ឬវីដេអូ", True)
        key = self.gemini_key()
        if not key:
            return self.set_status("សូមបញ្ចូល Gemini API Key (ខាងស្តាំ)", True)
        target = self.stt_target.currentData()
        is_video = os.path.splitext(src)[1].lower() in VIDEO_EXT
        t0 = time.time()
        s_prep = "រៀបចំឯកសារ"
        s_gemini = "Gemini ស្តាប់ & បកប្រែ" if target else "Gemini ស្តាប់"
        dub = self.stt_dub.isChecked()
        with_video = is_video and self.stt_video.isChecked()
        if dub and with_video and not self.confirm_overlays(src):
            return
        self.begin_stages(f"សំឡេង → SRT ({os.path.basename(src)})",
                          [s_prep, s_gemini, "រក្សាទុក SRT"] + (self.dub_stages(with_video) if dub else []))
        self.enter_stage(s_prep)

        def start(tmp):
            base = backend.safe_name(os.path.splitext(os.path.basename(src))[0]) or "audio"
            job = transcribe.start_job(tmp, key, self.stt_model.currentText(), self.stt_gender.isChecked(),
                                       target, OUTPUT_DIR, base, backend.gemini_post)
            self.set_busy(True)
            action = "ស្តាប់ និងបកប្រែ" if target else "ស្តាប់"
            self.watch_job(job, lambda s: f"Gemini កំពុង{action} {s['done']}/{s['total']} ផ្នែក (5 នាទី/ផ្នែក)...",
                           done, lambda s: s_gemini, "ផ្នែក")

        def done(s):
            self.enter_stage("រក្សាទុក SRT")
            srt_file = os.path.join(OUTPUT_DIR, s["file"])
            self.srt_path.setText(srt_file)
            self.set_cues(s["cues"])
            self.video_path.setText(src if with_video else "")
            self._log(f"   SRT: {s['file']} ({len(s['cues'])} បន្ទាត់)")
            self.set_result(srt_file, f"បាន SRT {len(s['cues'])} បន្ទាត់ ({time.time() - t0:.1f}s) — {s['file']}",
                            finish=not dub)
            self.tabs.setCurrentIndex(1)
            if dub:
                QTimer.singleShot(300, lambda: self.run_srt(chained=True))

        self.run_sync(lambda: self._audio_for_gemini(src), "កំពុងរៀបចំឯកសារ...", start)

    @staticmethod
    def _audio_for_gemini(src):
        """transcribe លុប input ពេលចប់ → ផ្តល់ច្បាប់ចម្លង។ វីដេអូ → ចម្លងតែសំឡេង (មិន decode, តូច ហើយលឿន
        ជាងចម្លងវីដេអូទាំងមូល)"""
        if os.path.splitext(src)[1].lower() not in VIDEO_EXT:
            fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(src)[1] or ".bin")
            os.close(fd)
            shutil.copyfile(src, tmp)
            return tmp
        fd, tmp = tempfile.mkstemp(suffix=".mka")
        os.close(fd)
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-map", "0:a:0",
                               "-vn", "-sn", "-dn", "-c:a", "copy", tmp],
                              capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0:
            os.remove(tmp)
            err = proc.stderr.decode("utf-8", "replace")
            if "matches no streams" in err or "does not contain any stream" in err:
                raise RuntimeError(f"{os.path.basename(src)} គ្មានសំឡេង")
            raise RuntimeError(f"អានសំឡេងពី {os.path.basename(src)} មិនបាន: {err[-200:]}")
        return tmp

    # ---- វីដេអូ → SRT ----
    # ---- បញ្ជីរឿង (Folder) ----
    def _vsrt_add(self, items):
        """items = [(folder, [videos], ឈ្មោះ SRT)]"""
        known = {(r["folder"], tuple(r["videos"])) for r in self.vsrt_rows}
        added = 0
        for folder, videos, stem in items:
            if videos and (folder, tuple(videos)) not in known:
                self.vsrt_rows.append({"folder": folder, "videos": videos, "stem": stem, "status": "waiting",
                                       "msg": ""})
                known.add((folder, tuple(videos)))
                added += 1
        self._vsrt_render()
        self.set_status(f"បានបន្ថែម {added} រឿង" if added else "រកមិនឃើញ Folder ដែលមានវីដេអូ", not added)

    def _vsrt_folders(self, folders):
        items = []
        for folder in folders:
            folder = os.path.normpath(folder)
            videos, _ = self._scan_folder(folder)
            items.append((folder, videos, os.path.basename(folder) or "video"))
        self._vsrt_add(items)

    def _vsrt_add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "ជ្រើស Folder រឿង")
        if folder:
            self._vsrt_folders([folder])

    def _vsrt_add_parent(self):
        parent = QFileDialog.getExistingDirectory(self, "ជ្រើស Folder មេ (ដែលមាន Folder រឿងនៅខាងក្នុង)")
        if parent:
            subs = sorted((os.path.join(parent, d) for d in os.listdir(parent)
                           if os.path.isdir(os.path.join(parent, d))), key=lambda p: natural_key(os.path.basename(p)))
            self._vsrt_folders([parent] + subs)

    def _vsrt_add_videos(self):
        """វីដេអូនីមួយៗ = រឿងមួយ (មិន Merge) → <ឈ្មោះវីដេអូ>.srt"""
        paths, _ = QFileDialog.getOpenFileNames(self, "ជ្រើសវីដេអូ", "", VIDEO_FILTER)
        self._vsrt_add([(os.path.dirname(p), [p], os.path.splitext(os.path.basename(p))[0])
                        for p in sorted(paths, key=lambda p: natural_key(os.path.basename(p)))])

    def _vsrt_remove(self):
        if self.vsrt_active:
            return
        for r in sorted({i.row() for i in self.vsrt_table.selectedIndexes()}, reverse=True):
            del self.vsrt_rows[r]
        self._vsrt_render()

    def _vsrt_clear(self):
        if not self.vsrt_active:
            self.vsrt_rows = []
            self._vsrt_render()

    def _vsrt_render(self):
        t = self.vsrt_table
        checked = [t.item(r, 0).checkState() == Qt.Checked if t.item(r, 0) else True for r in range(t.rowCount())]
        t.setRowCount(len(self.vsrt_rows))
        for r, row in enumerate(self.vsrt_rows):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on.setCheckState(Qt.Checked if (checked[r] if r < len(checked) else True) else Qt.Unchecked)
            n = len(row["videos"])
            srt = os.path.join(row["folder"], row["stem"] + ".srt")
            text, color = self._STATUS[row["status"]]
            items = [on, QTableWidgetItem(os.path.basename(row["folder"]) if n > 1 or row["stem"] ==
                                          os.path.basename(row["folder"]) else os.path.basename(row["videos"][0])),
                     QTableWidgetItem(f"{n} Part → Merge" if n > 1 else "1 វីដេអូ"),
                     QTableWidgetItem(("⚠ ជំនួស " if os.path.exists(srt) and row["status"] == "waiting" else "")
                                      + row["stem"] + ".srt"),
                     QTableWidgetItem(f"{text} {row['msg']}".strip())]
            items[1].setToolTip(row["folder"])
            items[2].setToolTip("\n".join(os.path.basename(v) for v in row["videos"]))
            items[3].setToolTip(srt)
            items[4].setForeground(QColor(theme.C[color]))
            items[4].setToolTip(row["msg"])
            for col, item in enumerate(items):
                t.setItem(r, col, item)

    # ---- ដំណើរការ ----
    def run_vsrt(self):
        if self.busy or self.vsrt_active or not self._check_ffmpeg():
            return
        t = self.vsrt_table
        queue = [r for r in range(len(self.vsrt_rows)) if t.item(r, 0) and t.item(r, 0).checkState() == Qt.Checked]
        if not queue:
            return self.set_status("សូមបន្ថែម Folder រឿង (ឬវីដេអូ) ហើយធីកយ៉ាងហោចណាស់មួយ", True)
        mode = self.vsrt_mode.currentData()
        key = ""
        trans = self.vsrt_trans.currentData() if mode != "gemini" else ""
        if mode == "gemini" or trans:
            key = self.gemini_key()
            if not key:
                return self.set_status("សូមបញ្ចូល Gemini API Key ឬ Bayon key (ខាងស្តាំ) — ឬជ្រើស 'មិនបកប្រែ'"
                                       if trans else
                                       "សូមបញ្ចូល Gemini API Key (ខាងស្តាំ) — ឬប្រើវិធី Whisper (ឥតគិតថ្លៃ)", True)
        beside = self.vsrt_beside.isChecked()
        if beside:
            exist = [r for r in queue if os.path.exists(self._vsrt_target(self.vsrt_rows[r]))]
            if exist:
                names = "\n".join("• " + self._vsrt_target(self.vsrt_rows[r]) for r in exist[:8])
                more = f"\n... និង {len(exist) - 8} ទៀត" if len(exist) > 8 else ""
                answer = QMessageBox.question(
                    self, "មាន SRT រួចហើយ",
                    f"រឿង {len(exist)} មាន .srt រួចហើយ:\n{names}{more}\n\n"
                    "Yes = ជំនួសឯកសារចាស់ · No = រំលងរឿងទាំងនោះ",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
                if answer == QMessageBox.Cancel:
                    return
                if answer == QMessageBox.No:
                    for r in exist:
                        self.vsrt_rows[r].update(status="skipped", msg="មាន SRT រួចហើយ")
                    queue = [r for r in queue if r not in exist]
                    self._vsrt_render()
                    if not queue:
                        return self.set_status("រឿងទាំងអស់មាន SRT រួចហើយ")
        lang = self.vsrt_wlang.currentData()
        if mode in ("sensevoice", "paraformer") and not funasr_mod.installed():
            if QMessageBox.question(self, "ដំឡើង FunASR",
                                    "SenseVoice / Paraformer (ស្តាប់សំឡេងលើកុំព្យូទ័រ ឥតគិតថ្លៃ) ត្រូវដំឡើងម្តង (~300 MB)។\n"
                                    "Model នឹងទាញយកពេលប្រើលើកដំបូង (~1 GB)។\n\nដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
                return
            return self._vsrt_pip(funasr_mod.PACKAGES, "FunASR", self.run_vsrt)
        need_whisper = mode == "whisper" or (mode == "auto" and any(
            not whisper_mod.pick_track(whisper_mod.embedded_tracks(v), lang)
            for r in queue for v in self.vsrt_rows[r]["videos"]))
        if need_whisper and not whisper_mod.installed():
            if QMessageBox.question(self, "ដំឡើង Whisper",
                                    "Whisper (ស្តាប់សំឡេងលើកុំព្យូទ័រ ឥតគិតថ្លៃ) ត្រូវដំឡើងម្តង (~100 MB)។\n"
                                    "Model នឹងទាញយកពេលប្រើលើកដំបូង (0.5–3 GB តាមកម្រិតដែលជ្រើស)។\n\n"
                                    "ដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
                return
            return self._vsrt_pip(whisper_mod.WHISPER_PACKAGES, "Whisper", self.run_vsrt)
        for r in queue:
            self.vsrt_rows[r].update(status="waiting", msg="")
        self.vsrt_queue, self.vsrt_total, self.vsrt_done = list(queue), len(queue), []
        self.vsrt_active, self.vsrt_stop, self.vsrt_cur = True, False, None
        self.vsrt_opts = {"mode": mode, "key": key, "model": self.vsrt_model.currentText(),
                          "target": self.vsrt_target.currentData(), "gender": self.vsrt_gender.isChecked(),
                          "beside": beside, "wmodel": self.vsrt_wmodel.currentData(), "wlang": lang,
                          "gpu": self.vsrt_gpu_ok, "trans": trans,
                          "trans_model": self.vsrt_trans_model.currentText()}
        self.btn_vsrt_stop.setEnabled(True)
        self.vsrt_t0 = time.time()
        how = {"auto": "Auto", "whisper": f"Whisper {self.vsrt_wmodel.currentData()} · "
                                          f"{'GPU' if self.vsrt_gpu_ok else 'CPU'}",
               "sensevoice": "SenseVoice", "paraformer": "Paraformer-zh + VAD",
               "embedded": "subtitle ស្រាប់", "gemini": "Gemini"}[mode]
        if trans:
            how += f" → បកប្រែ {trans} ({'Bayon' if backend.is_gateway_key(key) else 'Gemini'})"
        self._log(f"📝 វីដេអូ→SRT — {len(queue)} រឿង ({how})")
        self._vsrt_render()
        self._vsrt_next()

    @staticmethod
    def _vsrt_target(row):
        return os.path.join(row["folder"], row["stem"] + ".srt")

    def _vsrt_next(self):
        self._vsrt_cleanup()
        if self.vsrt_stop or not self.vsrt_queue:
            return self._vsrt_finish()
        r = self.vsrt_cur = self.vsrt_queue.pop(0)
        row = self.vsrt_rows[r]
        row.update(status="running", msg="")
        self._vsrt_render()
        videos, stem = row["videos"], row["stem"]
        name = os.path.basename(row["folder"]) if len(videos) > 1 else os.path.basename(videos[0])
        n = self.vsrt_total - len(self.vsrt_queue)
        o = self.vsrt_opts
        mode, multi = o["mode"], len(videos) > 1
        s_save, s_emb, s_whisper, s_merge = "រក្សាទុក SRT", "subtitle ស្រាប់", "Whisper ស្តាប់", "Merge វីដេអូ"
        s_gemini = "Gemini ស្តាប់ & បកប្រែ" if o["target"] else "Gemini ស្តាប់"
        s_fun = {"sensevoice": "SenseVoice ស្តាប់", "paraformer": "Paraformer ស្តាប់"}.get(mode, "")
        s_trans = "បកប្រែ"
        merge = [s_merge] if multi else []
        trans = [s_trans] if o.get("trans") else []
        stages = {"auto": [s_emb] + merge + [s_whisper] + trans + [s_save],
                  "whisper": merge + [s_whisper] + trans + [s_save],
                  "sensevoice": merge + [s_fun] + trans + [s_save], "paraformer": merge + [s_fun] + trans + [s_save],
                  "embedded": [s_emb] + trans + [s_save], "gemini": merge + ["ទាញសំឡេងចេញ", s_gemini, s_save]}[mode]
        self.begin_stages(f"📝 {n}/{self.vsrt_total}: {name}" + (f" ({len(videos)} Part)" if multi else ""), stages)
        self.vsrt_tmp = tempfile.mkdtemp(prefix="vsrt_")
        out_name = f"{stem}.srt"
        out_tmp = os.path.join(self.vsrt_tmp, out_name)

        def done(s):
            if o.get("trans") and not s.get("original_file"):  # ស្តាប់រួច → បកប្រែអត្ថបទ
                self.enter_stage(s_trans)
                job = transcribe.start_translate_job(os.path.join(self.vsrt_tmp, s["file"]), self.vsrt_tmp,
                                                     backend.safe_name(stem) + "_tr", o["trans"], o["key"],
                                                     o["trans_model"], backend.gemini_post)
                self.set_busy(True)
                return self.watch_job(job, lambda j: f"{name}: កំពុងបកប្រែ {j['done']}/{j['total']} ដុំ...",
                                      done, lambda j: s_trans, "ដុំ")
            self.enter_stage(s_save)
            saved = self._vsrt_save(row["folder"], stem, s, o["beside"])
            self.vsrt_done.append(saved[0])
            row.update(status="done", msg=f"{s['lines']} បន្ទាត់")
            self._vsrt_render()
            for path in saved:
                self._log(f"   💾 {path}")
            self.set_result(saved[0], f"{name}: បាន SRT {s['lines']} បន្ទាត់ → {os.path.basename(saved[0])}")
            QTimer.singleShot(200, self._vsrt_next)

        def with_source(then):
            """វីដេអូតែមួយ → ប្រើផ្ទាល់ · ច្រើន Part → Merge (ចម្លងផ្ទាល់ ដូចផ្ទាំង Auto) ជាមុនសិន"""
            if not multi:
                return then(videos[0])
            self.enter_stage(s_merge)
            job = video_merge.start_job(videos, self.vsrt_tmp, backend.safe_name(stem) or "story", False, [],
                                        faststart=False)
            self.set_busy(True)
            self.watch_job(job, lambda s: f"{name}: កំពុង Merge {len(videos)} Part {s['done']}%...",
                           lambda s: then(os.path.join(self.vsrt_tmp, s["file"])), lambda s: s_merge)

        def start_whisper(src):
            self.enter_stage(s_whisper)
            job = whisper_mod.start_job(src, out_tmp, o["wmodel"], o["wlang"], o["gpu"])
            self.set_busy(True)

            def label(s):
                if s["status"] == "download":
                    return f"កំពុងទាញយក model Whisper {o['wmodel']} (ម្តងគត់) {s['done']}%..."
                return (f"{name}: Whisper កំពុងស្តាប់ ({s.get('device') or '...'}) "
                        f"{fmt_dur(s['done'])} / {fmt_dur(s['total'])}")

            def finished(s):
                if s.get("language"):
                    self._log(f"   🎙 ភាសា: {s['language']} · {s.get('device')}")
                done({"file": out_name, "lines": s["lines"]})
            self.watch_job(job, label, finished, lambda s: s_whisper)

        def start_funasr(src):
            self.enter_stage(s_fun)
            job = funasr_mod.start_job(src, out_tmp, mode, o["wlang"])
            self.set_busy(True)

            def label(s):
                if s["status"] == "download":
                    return f"កំពុងទាញយក model {s_fun.split()[0]} (ម្តងគត់) {s['done']}%..."
                if s["status"] == "load":
                    return f"{name}: កំពុងបើក model {s_fun.split()[0]}..."
                return f"{name}: {s_fun} ({s.get('device') or '...'}) {fmt_dur(s['done'])} / {fmt_dur(s['total'])}"

            def finished(s):
                self._log(f"   🎙 {s_fun.split()[0]} · {'GPU' if 'cuda' in (s.get('device') or '') else 'CPU'} · "
                          f"{s['lines']} បន្ទាត់ · {s.get('seconds', 0):.1f}វិ"
                          + (" (model ផ្ទុករួចហើយ)" if s.get("reused") else ""))
                done({"file": out_name, "lines": s["lines"]})
            self.watch_job(job, label, finished, lambda s: s_fun)

        def start_gemini(src):
            self.enter_stage("ទាញសំឡេងចេញ")
            base = backend.safe_name(stem) or "video"

            def start(audio):
                job = transcribe.start_job(audio, o["key"], o["model"], o["gender"], o["target"], self.vsrt_tmp,
                                           base, backend.gemini_post)
                self.set_busy(True)
                self.watch_job(job, lambda s: f"{name}: Gemini កំពុងស្តាប់ {s['done']}/{s['total']} ផ្នែក...",
                               lambda s: done(dict(s, lines=len(s["cues"]))), lambda s: s_gemini, "ផ្នែក")
            self.run_sync(lambda: self._audio_for_gemini(src), f"{name}: កំពុងទាញសំឡេងចេញ...", start)

        if mode in ("auto", "embedded"):
            self.enter_stage(s_emb)

            def after(result):
                if result:
                    count, tracks = result
                    self._log(f"   📄 subtitle ស្រាប់: {tracks}" + (f" · ភ្ជាប់ {len(videos)} Part" if multi else ""))
                    return done({"file": out_name, "lines": count})
                if mode == "embedded":
                    raise RuntimeError(f"{name}: គ្មាន subtitle (អក្សរ) ក្នុងវីដេអូ"
                                       + (" គ្រប់ Part" if multi else "") + " — សាកវិធី Whisper")
                self._log("   គ្មាន subtitle ស្រាប់ → " + ("Merge → " if multi else "") + "Whisper")
                with_source(start_whisper)
            return self.run_sync(lambda: self._vsrt_embedded(videos, o["wlang"], out_tmp),
                                 f"{name}: កំពុងរក subtitle ក្នុងវីដេអូ...", after)
        if mode in ("sensevoice", "paraformer"):
            funasr_mod.prewarm(mode)  # ផ្ទុក model កំឡុងពេល Merge / រៀបចំប្រភព
        with_source({"whisper": start_whisper, "sensevoice": start_funasr, "paraformer": start_funasr}.get(mode, start_gemini))

    @staticmethod
    def _vsrt_embedded(videos, lang, out_srt):
        """subtitle ស្រាប់ក្នុង Part នីមួយៗ → SRT តែមួយ (រំកិលពេលតាមរយៈពេល Part មុនៗ ដូច Merge)។
        Part ណាមួយគ្មាន → None (ត្រូវប្រើ Whisper)"""
        cues, offset, used = [], 0.0, []
        tmp = out_srt + ".part.srt"
        for video in videos:
            track = whisper_mod.pick_track(whisper_mod.embedded_tracks(video), lang)
            if not track:
                return None
            whisper_mod.extract_embedded(video, track, tmp)
            with open(tmp, encoding="utf-8-sig", errors="replace") as f:
                for c in srt_dub.parse_srt(f.read()):
                    cues.append((c["start"] / 1000 + offset, c["end"] / 1000 + offset, c["text"]))
            used.append(track["lang"] or f"track {track['index'] + 1}")
            offset += video_dub.probe(video)[0]
        os.remove(tmp)
        if not cues:
            return None
        with open(out_srt, "w", encoding="utf-8") as f:
            for i, (a, b, text) in enumerate(cues, 1):
                f.write(f"{i}\n{whisper_mod._fmt(a)} --> {whisper_mod._fmt(b)}\n{text}\n\n")
        return len(cues), ", ".join(dict.fromkeys(used))

    def _vsrt_save(self, folder, stem, s, beside):
        """ចម្លង SRT ពីថតបណ្តោះអាសន្នទៅ Folder រឿង → [SRT ចម្បង, SRT ភាសាដើម]"""
        files = [s["file"]] + ([s["original_file"]] if s.get("original_file") else [])
        targets = [os.path.join(folder, stem + ".srt"), os.path.join(folder, "SRT_ភាសាដើម", stem + ".srt")]
        if beside:
            try:
                return [self._copy_srt(os.path.join(self.vsrt_tmp, f), dst) for f, dst in zip(files, targets)]
            except OSError as e:  # Folder សរសេរមិនបាន (ឧ. USB ការពារ) → ថត Output
                self._log(f"   ⚠ រក្សាទុកក្នុង Folder រឿងមិនបាន ({e}) — ប្រើថត Output ជំនួស")
        return [self._copy_srt(os.path.join(self.vsrt_tmp, f), os.path.join(OUTPUT_DIR, f"{stem}.srt" if i == 0
                                                                             else f"{stem}_orig.srt"))
                for i, f in enumerate(files)]

    @staticmethod
    def _copy_srt(src, dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        return dst

    def _vsrt_cleanup(self):
        if self.vsrt_tmp:
            shutil.rmtree(self.vsrt_tmp, ignore_errors=True)
            self.vsrt_tmp = None

    def _vsrt_failed(self, msg=""):
        if self.vsrt_cur is not None:
            self.vsrt_rows[self.vsrt_cur].update(status="failed", msg=msg)
            self._vsrt_render()
        QTimer.singleShot(200, self._vsrt_next)

    def _vsrt_request_stop(self):
        self.vsrt_stop = True
        self.btn_vsrt_stop.setEnabled(False)
        self.set_status("នឹងបញ្ឈប់បន្ទាប់ពីវីដេអូនេះចប់")

    def _vsrt_finish(self):
        self.vsrt_active = False
        self.btn_vsrt_stop.setEnabled(False)
        done, left = len(self.vsrt_done), len(self.vsrt_queue)
        self.vsrt_cur = None
        msg = (f"📝 ចប់ — ✓ {done}/{self.vsrt_total} SRT" + (f" · បញ្ឈប់ (នៅសល់ {left})" if left else "") +
               f" · សរុប {fmt_dur(time.time() - self.vsrt_t0)}")
        self._log(msg)
        self.set_status(msg, done < self.vsrt_total)
        if self.vsrt_done:
            self.last_result = self.vsrt_done[-1]

    # ---- Merge / Mute ----
    def run_merge(self, paths=None):
        if self.busy or not self._check_ffmpeg():
            return
        paths = paths or self.merge_list.paths()
        if len(paths) < 2:
            return self.set_status("សូមជ្រើសរើសវីដេអូយ៉ាងតិច 2", True)
        t0 = time.time()
        self.begin_stages(f"Merge {len(paths)} វីដេអូ", ["វិភាគវីដេអូ", "Merge"])
        self.enter_stage("វិភាគវីដេអូ")
        job = video_merge.start_job(paths, OUTPUT_DIR, backend._merge_base_name(paths[0]),
                                    self.merge_reencode.isChecked(), [])

        def done(s):
            mode = "ចម្លងផ្ទាល់" if s["mode"] == "copy" else "encode ឡើងវិញ"
            self.set_result(os.path.join(OUTPUT_DIR, s["file"]),
                            f"រួចរាល់ — {s['parts']} ផ្នែក → {fmt_dur(s['duration'])} · {fmt_size(s['size'])} · "
                            f"{mode} ({time.time() - t0:.1f}s)")
        self.set_busy(True, "កំពុង Merge...")
        mode_km = {"copy": "ចម្លងផ្ទាល់", "reencode": "encode ឡើងវិញ"}
        self.watch_job(job, lambda s: f"កំពុង Merge ({mode_km.get(s.get('mode'), '...')}) {s['done']}%...", done,
                       lambda s: "Merge" if s.get("mode") else "វិភាគវីដេអូ")

    def run_mute(self, paths=None, audio=None):
        """លុបសំឡេងដើម — បើមាន audio វីដេអូនឹងឮតែសំឡេងនោះប៉ុណ្ណោះ"""
        if self.busy or not self._check_ffmpeg():
            return
        if not paths:
            return self.set_status("សូមជ្រើសរើសវីដេអូ", True)
        bases = [backend.safe_name(os.path.splitext(os.path.basename(p))[0]) or "video" for p in paths]
        t0 = time.time()
        stage = "Mute សំឡេងដើម + ដាក់សំឡេងថ្មី" if audio else "Mute វីដេអូ"
        self.begin_stages(f"{stage} ({len(paths)} វីដេអូ)", [stage])
        self.enter_stage(stage)
        job = video_merge.start_mute_job(paths, bases, OUTPUT_DIR, audio=audio)

        def done(s):
            what = "វីដេអូឮតែសំឡេងថ្មី" if audio else "វីដេអូគ្មានសំឡេង"
            self.set_result(os.path.join(OUTPUT_DIR, s["files"][0]["name"]),
                            f"រួចរាល់ — {len(s['files'])} {what} ({time.time() - t0:.1f}s)")
        self.set_busy(True, "កំពុង Mute...")
        self.watch_job(job, lambda s: f"កំពុង Mute {s['done']}%...", done)

    # ================= ថតលទ្ធផល =================
    def _sync_outdir_button(self):
        self.btn_outdir.setText(f"💾 Output: {out_label()} ▾")
        self.btn_outdir.setToolTip(f"ថតរក្សាទុកលទ្ធផលទាំងអស់:\n{OUTPUT_DIR}")

    def _choose_output_dir(self):
        path = QFileDialog.getExistingDirectory(self, "ជ្រើសថតរក្សាទុកលទ្ធផល", OUTPUT_DIR)
        if path:
            self.set_output_dir(path)

    def set_output_dir(self, path, save=True):
        """ប្តូរថតលទ្ធផលសម្រាប់ការងារទាំងអស់ (GUI + backend) — ត្រឡប់ False បើប្រើមិនបាន"""
        global OUTPUT_DIR
        path = os.path.normpath(os.path.abspath(path))
        if hasattr(self, "studio_page"):
            self.studio_page.output_dir = path
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".aiteam1_write_test")
            with open(probe, "w"):
                pass
            os.remove(probe)
        except OSError as e:
            self.set_status(f"ប្រើថតនេះមិនបាន: {e}", True)
            return False
        OUTPUT_DIR = backend.OUTPUT_DIR = path
        if save:
            self.settings.setValue("output_dir", "" if path == os.path.normpath(DEFAULT_OUTPUT_DIR) else path)
            self.set_status(f"💾 លទ្ធផលនឹងរក្សាទុកក្នុង: {path}")
        self._sync_outdir_button()
        if hasattr(self, "simple_page") and hasattr(self.simple_page, "out_dir"):
            self.simple_page.out_dir.setText(path)
        self.refresh_files()
        return True

    # ================= files tab =================
    def refresh_files(self):
        tree = self.files_tree
        tree.clear()
        entries = []
        kinds = {".mp4": "វីដេអូ", ".mkv": "វីដេអូ", ".mov": "វីដេអូ", ".mp3": "សំឡេង", ".wav": "សំឡេង", ".srt": "SRT"}
        top = [e for e in os.scandir(OUTPUT_DIR) if not e.name.startswith(".")]
        for day in [e for e in top if e.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.name)]:
            top += [e for e in os.scandir(day.path) if e.is_dir()]  # Auto: Output/<ថ្ងៃ>/<រឿង>/ → បង្ហាញរឿងនីមួយៗ
        for e in top:
            if e.is_dir():
                files = [f for f in os.scandir(e.path) if f.is_file() and f.name.lower().endswith(".mp4")]
                if files:
                    entries.append((max(f.stat().st_mtime for f in files), e, files))
            elif os.path.splitext(e.name)[1].lower() in kinds:
                entries.append((e.stat().st_mtime, e, None))
        for mtime, e, files in sorted(entries, key=lambda x: x[0], reverse=True):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))
            if files is not None:
                total = sum(f.stat().st_size for f in files)
                parent = QTreeWidgetItem([e.name, f"ថត · {len(files)} វីដេអូ", fmt_size(total), when])
                parent.setData(0, Qt.UserRole, e.path)
                parent.setToolTip(0, e.name)
                for f in sorted(files, key=lambda f: natural_key(f.name)):
                    child = QTreeWidgetItem([f.name, "វីដេអូ", fmt_size(f.stat().st_size), ""])
                    child.setData(0, Qt.UserRole, f.path)
                    parent.addChild(child)
                tree.addTopLevelItem(parent)
            else:
                item = QTreeWidgetItem([e.name, kinds[os.path.splitext(e.name)[1].lower()],
                                        fmt_size(e.stat().st_size), when])
                item.setData(0, Qt.UserRole, e.path)
                item.setToolTip(0, e.name)
                tree.addTopLevelItem(item)

    def _selected_paths(self):
        return [i.data(0, Qt.UserRole) for i in self.files_tree.selectedItems()]

    def _selected_videos(self):
        """វីដេអូដែលបានជ្រើស — ជ្រើសថត = វីដេអូទាំងអស់ក្នុងថត"""
        out = []
        for p in self._selected_paths():
            if os.path.isdir(p):
                out += sorted((os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith(".mp4")),
                              key=lambda x: natural_key(os.path.basename(x)))
            elif os.path.splitext(p)[1].lower() in VIDEO_EXT:
                out.append(p)
        return out

    def _files_open(self):
        for p in self._selected_paths()[:5]:
            open_path(p)

    def _files_reveal(self):
        paths = self._selected_paths()
        reveal(paths[0] if paths else OUTPUT_DIR)

    def _files_merge(self):
        videos = self._selected_videos()
        if len(videos) < 2:
            return self.set_status("ជ្រើសថតដែលមានផ្នែកច្រើន ឬជ្រើសវីដេអូយ៉ាងតិច 2 (Ctrl+ចុច)", True)
        self.run_merge(videos)

    def _files_mute(self):
        videos = self._selected_videos()
        if not videos:
            return self.set_status("សូមជ្រើសវីដេអូ", True)
        self.run_mute(videos)

    def _files_use_srt(self):
        srts = [p for p in self._selected_paths() if p.lower().endswith(".srt")]
        if not srts:
            return self.set_status("សូមជ្រើសឯកសារ .srt", True)
        self.srt_path.setText(srts[0])
        self.load_srt_file(srts[0])
        self.tabs.setCurrentIndex(1)

    # ================= settings =================
    _CHECKS = ["auto_gender", "strip_parens", "fit", "orig_mute", "stt_gender", "stt_dub", "stt_video", "vsrt_gender",
               "batch_keep_merged", "keep_full", "ov_confirm", "brand_trim", "brand_trim_snap", "brand_one_dir",
               "orig_novocal"]
    _SPINS = ["max_speed", "workers", "orig_volume", "part_minutes", "brand_part"]
    # key ថ្មី → លំនាំដើមថ្មី (Mute សំឡេងដើម = បើក) មិនត្រូវជាន់ដោយតម្លៃចាស់ដែលបានរក្សាទុក
    _KEYS = {"orig_mute": "orig_mute_v2"}

    def _load_settings(self):
        s = self.settings
        # key ដែលដាក់ពីខាងក្រៅពេលកម្មវិធីកំពុងបើក (កម្មវិធីចាស់សរសេរ api_key ជាន់ពេលបិទ) → យកមកប្រើពេលបើកលើកក្រោយ
        pending = str(s.value("api_key_pending", "") or "").strip()
        if pending:
            s.setValue("api_key", pending)
            s.remove("api_key_pending")
        self.api_key.setText(", ".join(backend.parse_keys(s.value("api_key", ""))))  # លុបស្លាក "API Key:" ដែល paste ជាប់
        (self.rb_gemini if s.value("engine") == "gemini" else self.rb_edge).setChecked(True)
        for name, slider in (("rate", self.rate), ("pitch", self.pitch), ("volume", self.volume)):
            slider[1].setValue(int(s.value(name, 0)))
        self.gemini_model.setCurrentText(s.value("gemini_model", backend.GEMINI_MODELS[0]))
        self._select_data(self.gemini_voice, s.value("gemini_voice", "Kore"))
        self.gemini_style.setText(s.value("gemini_style", ""))
        self.stt_model.setCurrentText(s.value("stt_model", transcribe.MODELS[0]))
        i = self.stt_target.findData(s.value("stt_target", "km"))
        self.stt_target.setCurrentIndex(max(i, 0))
        self._select_data(self.vsrt_target, s.value("vsrt_target", "km"))
        self._select_data(self.vsrt_mode, s.value("vsrt_mode", "auto"))
        self._select_data(self.vsrt_wlang, s.value("vsrt_wlang", ""))
        self._select_data(self.vsrt_trans, s.value("vsrt_trans", ""))
        if s.value("vsrt_trans_model"):
            self.vsrt_trans_model.setCurrentText(s.value("vsrt_trans_model"))
        if s.contains("vsrt_wmodel"):
            self._select_data(self.vsrt_wmodel, s.value("vsrt_wmodel"))
        self.vsrt_model.setCurrentText(s.value("vsrt_model", transcribe.MODELS[0]))
        (self.vsrt_outdir if s.value("vsrt_place", "beside") == "output" else self.vsrt_beside).setChecked(True)
        self.audio_format.setCurrentText(s.value("audio_format", "mp3"))
        for name in self._CHECKS:
            key = self._KEYS.get(name, name)
            if s.contains(key):
                getattr(self, name).setChecked(s.value(key) in (True, "true", "1"))
        self.orig_duck.setCurrentIndex(int(s.value("orig_duck", 2)))
        for name in self._SPINS:
            if s.contains(name):
                widget = getattr(self, name)
                widget.setValue(type(widget.value())(float(s.value(name))))
        if not s.contains("workers_v2"):  # ម្តងគត់: លំនាំដើមចាស់ (12) → 32 ដើម្បីលឿនជាងមុន
            self.workers.setValue(max(self.workers.value(), 32))
            s.setValue("workers_v2", True)
        self._ov_load()
        for kind, cb in self.brand_use.items():
            if s.contains(f"brand_use_{kind}"):
                cb.setChecked(s.value(f"brand_use_{kind}") in (True, "true", "1"))
        for name in ("brand_trim_start", "brand_trim_len"):
            if s.contains(name):
                getattr(self, name).setTime(QTime(0, 0).addSecs(int(float(s.value(name)))))
        saved = s.value("output_dir", "")
        if saved and not self.set_output_dir(saved, save=False):
            self._log(f"⚠ ថត Output “{saved}” ប្រើមិនបាន (ឧ. ដោត USB/Drive មិនទាន់) — ប្រើថតដើមជំនួស")
        # ទំហំបង្អួចដែលរក្សាទុក ប្រើបានតែពេល UI scale ដដែល (scale ផ្សេង → ទំហំខុស: ធំជាងអេក្រង់ ឬតូចពេក)
        geom = s.value("geometry_v2")
        self._geom_restored = geom is not None and str(s.value("geometry_scale", "")) == os.environ.get("AITEAM1_UI_SCALE", "")
        if self._geom_restored:
            self.restoreGeometry(geom)
        self._fit_to_screen()

    def _save_settings(self):
        s = self.settings
        s.setValue("api_key", self.api_key.text().strip())
        s.setValue("engine", self.engine())
        for name, slider in (("rate", self.rate), ("pitch", self.pitch), ("volume", self.volume)):
            s.setValue(name, slider[1].value())
        if self.edge_lang.currentText():
            s.setValue("edge_lang", self.edge_lang.currentText())
        if self.edge_voice.currentData():
            s.setValue("edge_voice", self.edge_voice.currentData())
        s.setValue("gemini_model", self.gemini_model.currentText())
        s.setValue("gemini_voice", self.gemini_voice.currentData())
        s.setValue("gemini_style", self.gemini_style.text())
        for gender, combo in (("female", self.voice_female), ("male", self.voice_male)):
            if combo.currentData():
                s.setValue(f"voice_{gender}_{self.engine()}", combo.currentData())
        s.setValue("stt_model", self.stt_model.currentText())
        s.setValue("stt_target", self.stt_target.currentData())
        s.setValue("vsrt_target", self.vsrt_target.currentData())
        s.setValue("vsrt_mode", self.vsrt_mode.currentData())
        s.setValue("vsrt_wlang", self.vsrt_wlang.currentData())
        s.setValue("vsrt_wmodel", self.vsrt_wmodel.currentData())
        s.setValue("vsrt_trans", self.vsrt_trans.currentData())
        s.setValue("vsrt_trans_model", self.vsrt_trans_model.currentText())
        s.setValue("vsrt_model", self.vsrt_model.currentText())
        s.setValue("vsrt_place", "output" if self.vsrt_outdir.isChecked() else "beside")
        s.setValue("audio_format", self.audio_format.currentText())
        for name in self._CHECKS:
            s.setValue(self._KEYS.get(name, name), getattr(self, name).isChecked())
        for name in self._SPINS:
            s.setValue(name, getattr(self, name).value())
        s.setValue("orig_duck", self.orig_duck.currentIndex())
        self._ov_save()
        for kind, cb in self.brand_use.items():
            s.setValue(f"brand_use_{kind}", cb.isChecked())
        for name in ("brand_trim_start", "brand_trim_len"):
            s.setValue(name, QTime(0, 0).secsTo(getattr(self, name).time()))
        s.setValue("geometry_v2", self.saveGeometry())
        s.setValue("geometry_scale", os.environ.get("AITEAM1_UI_SCALE", ""))

    # ================= header / theme =================
    # ================= 📂 Explorer =================
    def _toggle_explorer(self, on):
        self.explorer.setVisible(on)
        self.settings.setValue("explorer_on", on)

    def _tab_kind(self, widget=None):
        widget = widget or self.tabs.currentWidget()
        return {self.text_tab: "text", self.srt_tab: "srt", self.overlay_tab: "overlay", self.brand_tab: "brand",
                self.stt_tab: "stt", self.vsrt_tab: "vsrt", self.merge_tab: "merge", self.batch_tab: "batch",
                self.files_tab: "files"}.get(widget)

    _TARGETS = {"text": "អត្ថបទ (.txt)", "srt": "SRT→វីដេអូ", "overlay": "Logo & Ads", "brand": "Logo ប៉ុណ្ណោះ",
                "stt": "សំឡេង→SRT", "vsrt": "វីដេអូ→SRT", "merge": "Merge", "batch": "Auto", "files": "—"}

    def _explorer_sync_target(self):
        kind = self._tab_kind()
        self.explorer.set_target(self._TARGETS.get(kind, ""), kind != "files")

    @staticmethod
    def _expand(paths, exts):
        """Folder → ឯកសារខាងក្នុងដែលត្រូវប្រភេទ (តម្រៀបតាមឈ្មោះ) · ឯកសារ → ដដែល បើត្រូវប្រភេទ"""
        out = []
        for p in paths:
            if os.path.isdir(p):
                try:
                    names = sorted(os.listdir(p), key=natural_key)
                except OSError:
                    continue
                out += [os.path.join(p, f) for f in names
                        if os.path.isfile(os.path.join(p, f)) and os.path.splitext(f)[1].lower() in exts]
            elif os.path.splitext(p)[1].lower() in exts:
                out.append(p)
        return list(dict.fromkeys(out))

    def _explorer_use(self, paths, target=None):
        """ឯកសារ/Folder ពី Explorer (ឬអូសទម្លាក់) → ផ្ទាំងដែលកំពុងបើក។ target = ប្រអប់ដែលទម្លាក់ចំ (បើមាន)"""
        paths = [os.path.normpath(p) for p in paths if p and os.path.exists(p)]
        if not paths:
            return
        kind = self._tab_kind()
        vexts, sexts = set(VIDEO_EXT), {".srt"}
        videos = self._expand(paths, vexts)
        dirs = [p for p in paths if os.path.isdir(p)]
        first = paths[0]
        if isinstance(target, QLineEdit) and target.isEnabled() and not target.isReadOnly() and os.path.isfile(first):
            target.setText(first)  # ទម្លាក់ចំប្រអប់ឯកសារ → ដាក់ផ្ទាល់
            if target is self.srt_path:
                self.load_srt_file(first)
            return self.set_status(f"✓ {os.path.basename(first)}")

        if kind == "text":
            txt = [p for p in paths if p.lower().endswith(".txt")]
            if not txt:
                return self.set_status("ផ្ទាំងអត្ថបទទទួលតែឯកសារ .txt", True)
            with open(txt[0], encoding="utf-8-sig", errors="replace") as f:
                self.text_edit.setPlainText(f.read())
            return self.set_status(f"✓ {os.path.basename(txt[0])}")
        if kind == "srt":
            srts, files = self._expand(paths, sexts), self._expand(paths, sexts | vexts)
            if len(srts) <= 1 and len(videos) <= 1 and not self.srtq_rows:
                if not srts and not videos:
                    return self.set_status("សូមជ្រើស .srt ឬវីដេអូ", True)
                if videos:
                    self.video_path.setText(videos[0])
                if srts:
                    self.srt_path.setText(srts[0])
                    self.load_srt_file(srts[0])
                else:
                    self.set_status(f"✓ វីដេអូ {os.path.basename(videos[0])} — ជ្រើស .srt ផង")
                return
            return self._srtq_add(files)  # ច្រើន → បញ្ជីច្រើនឯកសារ (ផ្គូតាមឈ្មោះ)
        if kind == "overlay":
            return self._explorer_overlay_menu(first)
        if kind in ("brand", "merge"):
            if not videos:
                return self.set_status("រកមិនឃើញវីដេអូ", True)
            (self.brand_list if kind == "brand" else self.merge_list).add_paths(videos)
            return self.set_status(f"✓ បានបន្ថែម {len(videos)} វីដេអូ")
        if kind == "stt":
            files = self._expand(paths, vexts | set(explorer_mod.AUDIO))
            if not files:
                return self.set_status("សូមជ្រើសឯកសារសំឡេង ឬវីដេអូ", True)
            self.stt_path.setText(files[0])
            return self.set_status(f"✓ {os.path.basename(files[0])}")
        if kind == "vsrt":
            if dirs:  # Folder = រឿងមួយ (Part ទាំងអស់ → Merge)
                return self._vsrt_folders(dirs)
            return self._vsrt_add([(os.path.dirname(p), [p], os.path.splitext(os.path.basename(p))[0])
                                   for p in videos])
        if kind == "batch":
            return self._batch_add(dirs or list(dict.fromkeys(os.path.dirname(p) for p in paths)))
        if kind == "files" and os.path.isfile(first):
            open_path(first)

    def _explorer_overlay_menu(self, path):
        """ផ្ទាំង Logo & Ads — សួរថាដាក់ឯកសារនេះជាអ្វី"""
        if not os.path.isfile(path):
            return self.set_status("សូមជ្រើសឯកសារ (មិនមែន Folder)", True)
        ext = os.path.splitext(path)[1].lower()
        menu = QMenu(self)
        menu.addSection(os.path.basename(path))
        if ext in explorer_mod.IMAGE or ext in VIDEO_EXT:
            menu.addAction("🏷 ដាក់ជា Logo", lambda: (self.ov["lg"]["path"].setText(path),
                                                      self.ov["lg"]["on"].setChecked(True)))
            menu.addAction("🏷 ដាក់ជា Logo 2", lambda: (self.ov["lg2"]["path"].setText(path),
                                                        self.ov["lg2"]["on"].setChecked(True)))
            menu.addAction("📺 ដាក់ជា Lower third", lambda: (self.ov["lt"]["path"].setText(path),
                                                            self.ov["lt"]["on"].setChecked(True)))
        if ext in VIDEO_EXT:
            menu.addAction("📢 Ads កណ្តាល", lambda: self.ad["path"].setText(path))
            menu.addAction("📢 Ads ចុង", lambda: self.ad["path_end"].setText(path))
            menu.addAction("👁 វីដេអូសម្រាប់ Preview", lambda: (self.video_path.setText(path),
                                                               self._ov_timer.start(50)))
        if len(menu.actions()) <= 1:
            return self.set_status("ផ្ទាំងនេះទទួលរូបភាព ឬវីដេអូ", True)
        menu.exec_(self.cursor().pos())

    def _build_header(self):
        header = QFrame()
        header.setObjectName("header")
        lay = QHBoxLayout(header)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(12)
        logo = QLabel("🎙")
        logo.setObjectName("logo")
        logo.setFixedSize(52, 52)
        logo.setAlignment(Qt.AlignCenter)
        logo_png = os.path.join(backend.BASE_DIR, "logo.png")
        if os.path.isfile(logo_png):  # logo របស់កម្មវិធី (Dubber Ultra)
            logo.setText("")
            pm = QPixmap(logo_png)
            dpr = self.devicePixelRatioF()
            pm = pm.scaled(int(52 * dpr), int(52 * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            logo.setPixmap(pm)
        lay.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title_row = QHBoxLayout()
        title = QLabel("Mr.Reach Dubber Ultimate")
        title.setObjectName("appTitle")
        self.app_title = title
        title_row.addWidget(title)
        version = updater.local_version()
        if version != "0":
            pill = QLabel(f"v{version}")
            pill.setObjectName("pill")
            title_row.addWidget(pill)
        title_row.addWidget(theme.StatusDot())  # HUD: ចំណុចស្ថានភាពតុបតែង (ភ្លឹបភ្លែតយឺត)
        title_row.addStretch()
        titles.addLayout(title_row)
        sub = QLabel(APP_SUB)
        sub.setObjectName("appSub")
        self.app_sub = sub
        titles.addWidget(sub)
        lay.addLayout(titles, 1)

        self.btn_explorer = QPushButton("📂 Explorer")
        self.btn_explorer.setCheckable(True)
        self.btn_explorer.setToolTip("បង្ហាញ/លាក់ Explorer ខាងឆ្វេង — ជ្រើសវីដេអូផ្ទាល់ពីក្នុងកម្មវិធី")
        self.btn_explorer.toggled.connect(self._toggle_explorer)
        self.btn_update = QPushButton("🔄 Update")
        about = QPushButton("ⓘ")
        self.btn_layout = QPushButton("🧭 ប្លង់ ▾")
        self.btn_layout.setToolTip("ប្លង់កម្មវិធី — Studio: របារមុខងារខាងឆ្វេង (គ្រប់មុខងារ) · Classic: ទំព័រ Auto តែមួយ ដូចមុន")
        lm = QMenu(self.btn_layout)
        lm.addAction("🧭 Studio — របារមុខងារខាងឆ្វេង (ថ្មី)", lambda: self._set_layout("studio"))
        lm.addAction("✨ Classic — ទំព័រ Auto តែមួយ (ចាស់)", lambda: self._set_layout("classic"))
        self.btn_layout.setMenu(lm)
        self.btn_scale = QPushButton(f"🔍 {self._scale_label(self.settings.value('ui_scale', 'auto'))} ▾")
        self.btn_scale.setToolTip("ទំហំកម្មវិធី — Auto ប្តូរឱ្យ UI ទាំងអស់សមល្មមពេញអេក្រង់ (តាមទំហំអេក្រង់ និង Windows Scale)")
        menu = QMenu(self.btn_scale)
        for key, label in UI_SCALES:
            menu.addAction(label, lambda k=key: self._set_ui_scale(k))
        self.btn_scale.setMenu(menu)
        self.btn_lang = QPushButton("🌐 ខ្មែរ" if i18n.LANG == "en" else "🌐 English")
        self.btn_lang.setToolTip("ភាសាកម្មវិធី — English / ខ្មែរ")
        self.btn_lang.clicked.connect(self._toggle_lang)
        for b in (self.btn_explorer, self.btn_layout, self.btn_scale, self.btn_lang, self.btn_update, about):
            b.setObjectName("ghost")
            b.setCursor(Qt.PointingHandCursor)
            lay.addWidget(b)
        self.btn_update.setToolTip("ពិនិត្យ Update")
        about.setToolTip("អំពីកម្មវិធី")
        self.btn_update.clicked.connect(lambda: self.check_update(silent=False))
        about.clicked.connect(self._about)
        return header

    @staticmethod
    def _scale_label(key):
        return "Auto" if key == "auto" else f"{key}%"

    def _set_ui_scale(self, key):
        if key == self.settings.value("ui_scale", "auto"):
            return
        self.settings.setValue("ui_scale", key)
        self.btn_scale.setText(f"🔍 {self._scale_label(key)} ▾")
        if self.busy:
            return self.set_status("ទំហំថ្មីនឹងប្រើពេលបើកកម្មវិធីលើកក្រោយ")
        if QMessageBox.question(self, "ទំហំកម្មវិធី", "ត្រូវបើកកម្មវិធីឡើងវិញ ដើម្បីប្តូរទំហំ។ បើកឡើងវិញឥឡូវនេះ?") \
                == QMessageBox.Yes:
            self._restart()

    def _toggle_lang(self):
        i18n.set_lang("km" if i18n.LANG == "en" else "en")
        if self.busy:
            return self.set_status("ភាសាថ្មីនឹងប្រើពេលបើកកម្មវិធីលើកក្រោយ")
        if QMessageBox.question(self, "ភាសា", "ត្រូវបើកកម្មវិធីឡើងវិញ ដើម្បីប្តូរភាសា។ បើកឡើងវិញឥឡូវនេះ?") == QMessageBox.Yes:
            self._restart()

    def auto_scale_refit(self):
        """Auto scale: វាស់ទំហំដែល UI ត្រូវការពិត → ចងចាំ (ui_need) · True = ធំជាងអេក្រង់ ត្រូវបើកឡើងវិញ (ម្តងគត់)"""
        if self.settings.value("ui_scale", "auto") != "auto":
            return False
        # វាស់ក្រោយ layout រួច (មុន show តម្លៃធំជាងការពិត) — បង្ហាញក្រៅអេក្រង់មួយភ្លែត
        self.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.show()
        QApplication.processEvents()
        hint = self.minimumSizeHint()
        self.hide()
        self.setAttribute(Qt.WA_DontShowOnScreen, False)
        z = softzoom.Z  # soft zoom → ទំហំដែលវាស់បានតូចជាង design → បំប្លែងត្រឡប់
        need = f"{int(hint.width() / z) + 8}x{max(int(hint.height() / z) + 24, DESIGN_SIZE[1])}"
        changed = need != str(self.settings.value("ui_need", ""))
        if changed:
            self.settings.setValue("ui_need", need)
            self.settings.sync()
        avail = QApplication.primaryScreen().availableGeometry()
        try:
            qt_k = float(os.environ.get("QT_SCALE_FACTOR", "1"))
        except ValueError:
            qt_k = 1.0
        scale = qt_k * z / system_scale() if z < 0.999 else qt_k  # UI scale ដែលកំពុងប្រើ (ដូច ui_scale)
        too_big = hint.width() > avail.width() + 2 or hint.height() + TITLE_BAR / qt_k > avail.height() + 2
        return (too_big and changed and scale > AUTO_RANGE[0] + 0.001 and not os.environ.get("AITEAM1_RESCALED")
                and abs(ui_scale("auto") - scale) > 0.005)

    def show_fitted(self):
        """បើកបង្អួច: Auto scale ហើយគ្មានទំហំរក្សាទុក (ឬ scale ប្តូរ) → ពេញអេក្រង់ (Maximize) ឱ្យឃើញ UI ទាំងអស់"""
        if self.settings.value("ui_scale", "auto") == "auto" and not self._geom_restored:
            return self.showMaximized()
        self.show()

    def _fit_to_screen(self):
        """កុំឱ្យបង្អួចធំជាងអេក្រង់ (ឧ. ទំហំដែលបានរក្សាទុកពី Scale ផ្សេង)"""
        screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        avail = screen.availableGeometry()
        if self.width() > avail.width() - 16 or self.height() > avail.height() - 40:
            self.resize(min(self.width(), avail.width() - 16), min(self.height(), avail.height() - 40))
        if not avail.contains(self.frameGeometry().topLeft()):
            self.move(avail.left() + 8, avail.top() + 8)

    # ================= 🧭 Studio shell =================
    def _hud_decorate(self):
        """HUD: ជ្រុង bracket លើ panel ធំៗ · ពន្លឺ neon លើចំណងជើង · accessible name សម្រាប់ប៊ូតុង icon"""
        sp = self.simple_page
        for w in (self.findChild(QFrame, "header"), self.nav, sp.hero, sp.foot, sp.side, sp.router_panel,
                  self.status_box):
            theme.add_brackets(w)
        theme.glow(self.app_title)
        theme.name_icon_buttons(self)

    def _set_layout(self, mode):
        self.settings.setValue("ui_layout", mode)
        self._apply_layout(mode)

    def _apply_layout(self, mode):
        """studio = Sidebar ខាងឆ្វេង + គ្រប់ទំព័រ · classic = ទំព័រ Auto (+ Logo & Ads) ដូចមុន"""
        studio = mode == "studio"
        self.layout_mode = "studio" if studio else "classic"
        self.nav.setVisible(studio)
        self.tabs.tabBar().setVisible(not studio)  # Studio: Sidebar ជំនួស tab bar
        self.btn_layout.setText("🧭 Studio ▾" if studio else "✨ Classic ▾")
        if studio:
            self.nav.restyle()
        elif self.stack.currentWidget() is self.splitter:  # Classic មិនមានទំព័រ tab → ត្រឡប់ Auto
            self._go_page(self.simple_page)
        self._sync_nav()

    _TAB_BY_KEY = {"text": "text_tab", "srt": "srt_tab", "brand": "brand_tab", "stt": "stt_tab",
                   "vsrt": "vsrt_tab", "merge": "merge_tab", "batch": "batch_tab", "files": "files_tab"}

    def _nav_go(self, key):
        """ចុចធាតុក្នុង Sidebar (ឬ Ctrl+1…9)"""
        if key == "output":
            return open_path(OUTPUT_DIR)
        if key == "check":
            return self._health_check()
        if key == "tutorial":
            return tutorial.start(self)
        if key in ("auto", "settings", "router"):
            sp = self.simple_page
            self._go_page(sp)
            if key == "settings":
                sp.show_settings()
            elif key == "router":  # Dashboard (Live Traffic · គណនី · Log) លើទំព័រ Auto
                sp.router_panel.set_collapsed(False)
            return
        if key == "logo":
            return self._go_page(self.logo_page)
        if key == "studio":
            return self._go_page(self.studio_page)
        tab = getattr(self, self._TAB_BY_KEY[key])
        self.tabs.setCurrentWidget(tab)
        self._go_page(self.splitter)

    def _sync_nav(self):
        """ទំព័រប្តូរ (តាម Sidebar / ប៊ូតុងក្នុងទំព័រ / tab) → Sidebar · របារស្ថានភាព · ចំណងជើងរង ស៉ីគ្នា"""
        if not hasattr(self, "nav"):
            return
        cur = self.stack.currentWidget()
        on_tabs = cur is self.splitter
        key = ("auto" if cur is self.simple_page else "logo" if cur is self.logo_page
               else "studio" if cur is self.studio_page else self._tab_kind())
        self.nav.set_current(key)
        studio = getattr(self, "layout_mode", "studio") == "studio"
        self.status_box.setVisible(on_tabs and studio)  # 📊 ដំណើរការ របស់ផ្ទាំង tab
        self.btn_explorer.setVisible(on_tabs and studio)
        self.app_sub.setText(f"🧭 {shell.LABELS[key]}" if on_tabs and key in shell.LABELS else APP_SUB)

    # ================= ✨ Simple mode =================
    def _show_simple(self):
        """បើកកម្មវិធី → ទំព័រ Simple ជានិច្ច (ប្លង់ចាស់ដែលប្តូរបាន ត្រូវបានដកចេញ)"""
        self.stack.setCurrentWidget(self.simple_page)
        self.status_box.setVisible(False)
        self.btn_explorer.setVisible(False)
        self.simple_page.part.setValue(self.part_minutes.value())
        # លុបតែការនិយាយ (រក្សាទុក) មានអាទិភាព — កុំឱ្យ Mute ដោះវាចេញពេលបើកកម្មវិធី
        self.simple_page.mute.setChecked(self.orig_mute.isChecked() and not self.simple_page.novocal.isChecked())
        self.simple_page.duck.setCurrentIndex(self.orig_duck.currentIndex())
        self.simple_page.key.setText(backend.join_keys(self.api_key.text()))  # key ផ្ទាល់ខ្លួនតែប៉ុណ្ណោះ (មិនមែន License)
        self._simple_key_state()
        self._gpu_check()
        if simple_ui._vec():
            self.simple_page.boot()  # ចលនាបើកម៉ាស៊ីន (Linking... → ផ្ទាំងឡើង)
        else:
            simple_ui._fade_in(self.simple_page, 260)

    def _go_page(self, page):
        """ប្តូរទំព័រ ជាមួយចលនារំកិល (ទៅ Logo & Ads = ចូលពីស្តាំ · ត្រឡប់ = ចូលពីឆ្វេង)"""
        cur = self.stack.currentWidget()
        if page is cur:
            return
        btn = getattr(cur, "btn_settings", None)  # ទំព័រ tab (splitter) គ្មានផ្ទាំងការកំណត់អណ្តែត
        if btn and btn.isChecked():  # បិទផ្ទាំងការកំណត់មុនចាកចេញ
            btn.setChecked(False)
        if page is self.logo_page:
            page.restyle()
            self._ov_timer.start(50)
        old = self.stack.grab()
        page.resize(self.stack.size())
        self.stack.setCurrentWidget(page)
        if page.layout():  # ទំព័រមិនទាន់ធ្លាប់បង្ហាញ → រៀបទំហំមុនថតរូប (កុំឲ្យទទេពេលរំកិល) · QSplitter គ្មាន layout
            page.layout().activate()
        new = self.stack.grab()
        vector_fx.SlideOverlay(self.stack, old, new, forward=page is self.logo_page)

    def _simple_load(self):
        sp, s = self.simple_page, self.settings
        self._select_data(sp.voice, s.value("simple_voice", "km-KH-SreymomNeural"))
        self._select_data(sp.lang, s.value("simple_lang", "zh"))
        sp.use_brand.setChecked(s.value("simple_brand", "false") in (True, "true"))
        sp.novocal.setChecked(s.value("simple_novocal", "false") in (True, "true"))
        self._select_data(sp.asr, s.value("simple_asr", "gemini"))
        sp.clean_voice.setChecked(s.value("simple_clean_voice", "true") in (True, "true"))
        sp.clean_voice.toggled.connect(lambda on: s.setValue("simple_clean_voice", on))
        sp.merge.setChecked(s.value("simple_merge", "true") in (True, "true"))
        sp.merge.toggled.connect(lambda on: s.setValue("simple_merge", on))
        # 💾 ថត Output — ការកំណត់តែមួយជាមួយផ្ទាំងផ្សេង (set_output_dir)
        sp.out_dir.setText(OUTPUT_DIR)
        sp.btn_out_pick.clicked.connect(self._choose_output_dir)
        sp.btn_out_reset.clicked.connect(lambda: self.set_output_dir(DEFAULT_OUTPUT_DIR))
        sp.asr.currentIndexChanged.connect(lambda _: s.setValue("simple_asr", sp.asr.currentData()))
        sp.novocal.toggled.connect(lambda on: s.setValue("simple_novocal", on))
        # ការកំណត់រួមជាមួយផ្ទាំងធម្មតា
        sp.part.valueChanged.connect(self.part_minutes.setValue)
        sp.keep_full.setChecked(self.keep_full.isChecked())
        sp.keep_full.toggled.connect(self.keep_full.setChecked)
        sp.mute.toggled.connect(self.orig_mute.setChecked)
        sp.duck.setCurrentIndex(self.orig_duck.currentIndex())
        sp.duck.currentIndexChanged.connect(self.orig_duck.setCurrentIndex)
        sp.key.textChanged.connect(lambda t: (self.api_key.setText(", ".join(backend.parse_keys(t))),
                                              self._simple_key_state()))
        sp.voice.currentIndexChanged.connect(lambda _: s.setValue("simple_voice", sp.voice.currentData()))
        sp.lang.currentIndexChanged.connect(lambda _: s.setValue("simple_lang", sp.lang.currentData()))
        sp.use_brand.toggled.connect(lambda on: s.setValue("simple_brand", on))
        # ☁ Google Drive — Link/ពាក្យសម្ងាត់ នៅក្នុង QSettings តែប៉ុណ្ណោះ (មិនមែនក្នុងឯកសារកម្មវិធី)
        sp.gd_on.setChecked(s.value("gd_on", "false") in (True, "true"))
        sp.gd_url.setText(s.value("gd_url", ""))
        sp.gd_secret.setText(s.value("gd_secret", ""))
        sp.gd_on.toggled.connect(lambda on: s.setValue("gd_on", on))
        sp.gd_url.textChanged.connect(lambda t: s.setValue("gd_url", t.strip()))
        sp.gd_secret.textChanged.connect(lambda t: s.setValue("gd_secret", t))
        sp.btn_gd_test.clicked.connect(self._gd_test)
        sp.btn_check.clicked.connect(self._health_check)
        # Server OpenAI-compatible ផ្ទាល់ខ្លួន (Base URL) — QSettings តែប៉ុណ្ណោះ
        backend.OPENAI_BASE_URL = "" if self._client_mode() else s.value("openai_base_url", "")
        sp.base_url.setText(backend.OPENAI_BASE_URL)
        # ⚡ Gemini Router ក្នុងកម្មវិធី (Direct) — ត្រូវដឹងមុន _sync_model_combos (_custom_url ពឹងលើវា)
        # Router ភ្ជាប់មកជាមួយកម្មវិធី → បើកស្រាប់ តែពេលអ្នកប្រើមិនទាន់មាន key / Server (អ្នកប្រើចាស់ដែលមាន key នៅដដែល)
        fresh = (gemini_direct.is_valid(gemini_direct.BUNDLED) and not str(s.value("api_key", "") or "").strip()
                 and not str(s.value("openai_base_url", "") or "").strip())
        backend.ROUTER_DIRECT = backend.ROUTER_ENABLED and s.value("router_direct", "true" if fresh else "false") in (True, "true")
        backend.ROUTER_DIR = s.value("router_dir", "")
        # ឥឡូវដឹង key + Base URL → combo Model នៃផ្ទាំងផ្សេងៗ (OpenAI ឬ Gemini) ហើយជ្រើស model ដែលរក្សាទុកវិញ
        self._sync_model_combos({self.stt_model: s.value("stt_model", ""), self.vsrt_model: s.value("vsrt_model", ""),
                                 self.vsrt_trans_model: s.value("vsrt_trans_model", "")})

        def set_base(t):
            backend.OPENAI_BASE_URL = t.strip()
            s.setValue("openai_base_url", t.strip())
            self._router_models_for = None  # Server ប្តូរ → ទាញបញ្ជី model ថ្មី
            self._router_model_ids = []
            self._sync_model_combos()
            self._simple_key_state()
        sp.base_url.textChanged.connect(set_base)
        sp.router_direct.setChecked(backend.ROUTER_DIRECT)
        sp.router_row.setVisible(backend.ROUTER_DIRECT)
        sp.router_dir.setText(backend.ROUTER_DIR)
        sp.router_dir.setPlaceholderText(gemini_direct.find_router_dir() or "ថត Gemini Router (មាន engine.py)")
        self._direct_timer = QTimer(self)
        self._direct_timer.setInterval(1500)
        self._direct_timer.timeout.connect(self._direct_poll)

        def set_direct(on):
            backend.ROUTER_DIRECT = on
            s.setValue("router_direct", on)
            sp.router_row.setVisible(on)
            self._router_models_for = None  # បញ្ជី model ប្តូរ (Router ↔ Server/Bayon)
            self._router_model_ids = []
            self._sync_model_combos()
            if on:
                self._direct_start()
            else:
                self._direct_stop()
            self._simple_key_state()
        sp.router_direct.toggled.connect(set_direct)

        def set_router_dir(t):
            backend.ROUTER_DIR = t.strip()
            s.setValue("router_dir", t.strip())
        sp.router_dir.textChanged.connect(set_router_dir)
        sp.btn_router_dir.clicked.connect(self._direct_browse)
        # របារ 🔀 Gemini Router លើទំព័រ Auto ↔ checkbox ក្នុងការកំណត់ (តម្លៃតែមួយ)
        sp.router_on.setChecked(backend.ROUTER_DIRECT)
        sp.router_on.toggled.connect(lambda on: sp.router_direct.isChecked() != on and sp.router_direct.setChecked(on))
        sp.router_direct.toggled.connect(lambda on: sp.router_on.isChecked() != on and sp.router_on.setChecked(on))
        sp.btn_router_cfg.clicked.connect(self._router_settings)
        sp.btn_api.clicked.connect(self._api_key_window)
        self._perf_fill()
        sp.perf_level.currentIndexChanged.connect(self._perf_changed)
        sp.btn_guide.clicked.connect(lambda: tutorial.start(self, "s"))
        saved_fast = s.value("fast_mode")  # មិនទាន់ធ្លាប់ជ្រើស → PC ខ្សោយគ្មាន NVIDIA បើកឱ្យស្វ័យប្រវត្តិ
        sp.fast.setChecked(perf.default_fast() if saved_fast is None else saved_fast in (True, "true"))
        perf.set_fast(sp.fast.isChecked())
        sp.fast.toggled.connect(lambda on: (s.setValue("fast_mode", on), perf.set_fast(on)))
        sp.btn_spec.clicked.connect(lambda: self._perf_fill(refresh=True))
        sp.btn_api.setVisible(not self._client_mode())
        sp.btn_as_client.setVisible(bool(backend.RELAY_URL) and licensing.enabled() and licensing.is_owner())
        sp.btn_as_client.clicked.connect(self._toggle_client_view)
        # Dashboard បត់/លា — រក្សាទុក
        sp.router_panel.set_collapsed(s.value("router_panel_collapsed", "false") in (True, "true"), emit=False)
        sp.router_panel.collapsed_changed.connect(lambda on: s.setValue("router_panel_collapsed", on))
        self._direct_show(gemini_direct.status_text() if backend.ROUTER_DIRECT else "○ មិនទាន់បើក")
        if not backend.ROUTER_ENABLED:  # Router ត្រូវបានដកចេញ → លាក់គ្រប់កន្លែង
            sp.router_ui = False
            for w in (sp.router_bar, sp.router_panel, sp.router_direct, sp.router_row):
                w.hide()
        if backend.ROUTER_DIRECT:
            self._direct_start()
        # Model របស់ Server ផ្ទាល់ខ្លួន — ទាញពី /v1/models ពេល Server សកម្ម (ក្នុង _simple_key_state)
        self._router_models_for = None
        sp.model.currentIndexChanged.connect(
            lambda _: sp.model.currentData() and s.setValue("simple_model", sp.model.currentData()))
        sp.btn_models.clicked.connect(lambda: self._load_router_models(force=True))
        sp.model.currentIndexChanged.connect(lambda _: self._uses_openai() and self._simple_key_state())  # បង្ហាញតម្លៃ
        # 🏷 OpenAI Tracking ID — QSettings តែប៉ុណ្ណោះ · ផ្ញើជាមួយសំណើ OpenAI នីមួយៗ
        backend.OPENAI_TRACKING_ID = s.value("openai_tracking_id", "")
        sp.tracking_id.setText(backend.OPENAI_TRACKING_ID)

        def set_tracking(t):
            backend.OPENAI_TRACKING_ID = t.strip()
            s.setValue("openai_tracking_id", t.strip())
        sp.tracking_id.textChanged.connect(set_tracking)
        self._show_simple()

    def _router_settings(self):
        """បើកការកំណត់ត្រង់ផ្នែក Gemini Router (ថត Router · model)"""
        sp = self.simple_page
        self._go_page(sp)
        sp.show_settings()
        QTimer.singleShot(450, lambda: sp.side_scroll.ensureWidgetVisible(sp.router_direct, 0, 160))

    def _direct_show(self, text):
        """ស្ថានភាព Gemini Router — ក្នុងការកំណត់ និងលើរបារទំព័រ Auto"""
        sp = self.simple_page
        sp.router_state.setText(text)
        sp.router_led.setText(text)

    def _direct_start(self):
        """បើក engine របស់ Gemini Router ក្នុង process នេះ (thread ផ្ទាល់) ហើយតាមដានស្ថានភាពរហូត ready"""
        sp = self.simple_page
        folder = gemini_direct.find_router_dir(backend.ROUTER_DIR)
        if not folder:
            return self._direct_show("⚠ រកមិនឃើញថត Gemini Router (engine.py + profiles/) — ចុច 📂 ជ្រើសថត")
        if not backend.ROUTER_DIR:
            sp.router_dir.setText(folder)  # រកឃើញដោយស្វ័យប្រវត្តិ → រក្សាទុក
        gemini_direct.start(folder, os.path.join(os.path.dirname(self._log_path()), "router_direct.log"))
        self._direct_show(gemini_direct.status_text())
        self._direct_timer.start()

    def _direct_poll(self):
        sp = self.simple_page
        self._direct_show(gemini_direct.status_text())
        if gemini_direct.status()["status"] != "starting":
            self._direct_timer.stop()
            self._file_log(f"router direct: {gemini_direct.status_text()}")
            self._simple_key_state()

    def _direct_stop(self):
        self._direct_timer.stop()
        threading.Thread(target=gemini_direct.stop, daemon=True).start()  # បិទ Chrome នៅខាងក្រោយ
        self._direct_show("○ បិទ")

    def _direct_browse(self):
        sp = self.simple_page
        d = QFileDialog.getExistingDirectory(self, "ថត Gemini Router (មាន engine.py)",
                                             backend.ROUTER_DIR or "D:/Software")
        if not d:
            return
        if not gemini_direct.is_valid(d):
            return QMessageBox.warning(self, "ថតមិនត្រឹមត្រូវ",
                                       f"{d}\n\nគ្មាន engine.py — សូមជ្រើសថត Gemini Router (ឧ. Gemini Router 1-2)")
        sp.router_dir.setText(d)
        if backend.ROUTER_DIRECT and gemini_direct.status()["status"] in ("off", "error"):
            self._direct_start()

    def _uses_router(self):
        """key ទៅ Server ផ្ទាល់ខ្លួន (Base URL + key ដែលមិនមែន Google/Bayon/License)"""
        key = self.gemini_key()
        return bool(key) and bool(backend._custom_url()) and not key.upper().startswith("AT1-") \
            and not all(k.startswith(("AIza", "bayon_sk_")) for k in backend.parse_keys(key))

    def _uses_openai(self):
        """key sk-… ដោយគ្មាន Server ផ្ទាល់ខ្លួន → OpenAI (ChatGPT) API"""
        key = self.gemini_key()
        keys = backend.parse_keys(key) if key else []
        return bool(keys) and all(backend.is_openai_key(k) for k in keys)

    def _model_combos(self):
        """combo "Model" នៃផ្ទាំងផ្សេងៗ (សំឡេង→SRT · វីដេអូ→SRT · បកប្រែ SRT) — currentText() = model id"""
        return [c for c in (getattr(self, n, None) for n in ("stt_model", "vsrt_trans_model", "vsrt_model")) if c]

    def _sync_model_combos(self, saved=None):
        """key OpenAI → combo Model បង្ហាញ model ChatGPT (tooltip = តម្លៃ) · key ផ្សេង → Gemini ដូចដើម
        saved = {combo: model ពី settings} ឱ្យជ្រើសវិញបន្ទាប់ពីប្តូរបញ្ជី"""
        openai = self._uses_openai()
        # Server ផ្ទាល់ខ្លួន (Gemini Router) → បញ្ជី model ពិតរបស់ Server (GET /v1/models, ឧ. gemini-4-hydrogen)
        router_ids = list(getattr(self, "_router_model_ids", None) or []) if self._uses_router() else []
        want = [m[0] for m in backend.OPENAI_MODELS] if openai else router_ids or list(transcribe.MODELS)
        router_default = "gemini-4-hydrogen" if "gemini-4-hydrogen" in want else want[0]
        for combo in self._model_combos():
            cur = (saved or {}).get(combo) or combo.currentText()
            if [combo.itemText(i) for i in range(combo.count())] != want:
                combo.blockSignals(True)
                combo.clear()
                combo.addItems(want)
                if openai:
                    for i, (_, name, inp, out) in enumerate(backend.OPENAI_MODELS):
                        combo.setItemData(i, f"{name} · ${inp:.2f} / ${out:.2f} ក្នុង 1M token (ចូល / ចេញ)", Qt.ToolTipRole)
                combo.blockSignals(False)
            combo.setCurrentText(cur if cur in want else backend.OPENAI_DEFAULT_MODEL if openai
                                 else router_default if router_ids else want[0])
            combo.setToolTip("Model OpenAI (ChatGPT) · $ ក្នុង 1M token ចូល / ចេញ — ដាក់ mouse លើ model ដើម្បីមើលតម្លៃ\n"
                             "ផ្ទាំងដែលស្តាប់សំឡេង (Gemini ស្តាប់) ត្រូវការ key Gemini/Bayon/Relay" if openai else "")

    def _load_router_models(self, force=False):
        """ទាញ model ទាំងអស់ពី Server ផ្ទាល់ខ្លួន (GET /v1/models) ទៅក្នុង combo — ម្តងក្នុងមួយ Server
        OpenAI → បញ្ជីក្នុងកម្មវិធី ជាមួយតម្លៃក្នុង 1M token (មិនបាច់ទាញ)"""
        sp = self.simple_page
        url = "openai" if self._uses_openai() else backend.OPENAI_BASE_URL
        if not force and self._router_models_for == url:
            return
        self._router_models_for = url
        if url == "openai":
            want = sp.model.currentData() or QSettings("KhmerTTS", "Studio").value("simple_model", "")
            sp.model.blockSignals(True)
            sp.model.clear()
            for mid, name, inp, out in backend.OPENAI_MODELS:
                sp.model.addItem(f"{name}  ·  ${inp:.2f} / ${out:.2f}", mid)
            sp.model.blockSignals(False)
            self._select_data(sp.model, want if sp.model.findData(want) >= 0 else backend.OPENAI_DEFAULT_MODEL)
            sp.btn_models.setEnabled(False)
            sp.model.setToolTip("Model OpenAI · តម្លៃ $ ក្នុង 1M token (ចូល / ចេញ) — ពី developers.openai.com (វិច្ឆិកា 2026)\n"
                                "វាស់លើរឿងពិត: 1000 បន្ទាត់ ≈ 13k token ចូល + 18k ចេញ (GPT-6 Luna ≈ $0.01 · GPT-6.1 Sol ≈ $0.21)")
            return
        key = self.gemini_key()
        sp.btn_models.setEnabled(False)

        def show(models):
            if backend.OPENAI_BASE_URL != url:
                return  # Server ប្តូរទៀតពេលកំពុងទាញ
            # combo Model នៃផ្ទាំងផ្សេងៗ (សំឡេង→SRT · វីដេអូ→SRT · បកប្រែ SRT) ក៏បង្ហាញ model របស់ Server ដែរ
            self._router_model_ids = [mid for mid, _ in models or []]
            self._sync_model_combos()
            want = sp.model.currentData() or QSettings("KhmerTTS", "Studio").value("simple_model", "gemini-3.8-flash")
            sp.model.blockSignals(True)
            sp.model.clear()
            for mid, name in models or [(m, m) for m in transcribe.MODELS]:
                sp.model.addItem(name if name == mid else f"{name}  ({mid})", mid)
            sp.model.blockSignals(False)
            self._select_data(sp.model, want)
            if sp.model.findData(want) < 0:
                self._select_data(sp.model, "gemini-3.8-flash")
            sp.btn_models.setEnabled(True)
            sp.model.setToolTip(f"{sp.model.count()} model ពី {url}" if models else
                                "ទាញបញ្ជី model ពី Server មិនបាន → បញ្ជីធម្មតា (ចុច ↻ សាកម្តងទៀត)")

        def failed(e):
            self._file_log(f"router models: {e[-200:]}")
            self._router_models_for = None  # ឱ្យសាកម្តងទៀតពេលក្រោយ
            show([])
        worker = Worker(lambda: backend.custom_models(key))
        worker.done.connect(show)
        worker.failed.connect(failed)
        self._start_worker(worker)

    def _simple_key_state(self):
        key = self.gemini_key()
        sp = self.simple_page
        router, openai = self._uses_router(), self._uses_openai()
        sp.model_row.setVisible(router or openai)  # ជ្រើស model តែពេល Server ផ្ទាល់ខ្លួន / OpenAI (Relay/Bayon = 3.8 Flash)
        sp.tracking_row.setVisible(openai)
        if router or openai:
            self._load_router_models()
        if not key:
            sp.key_state.setText("⚠ ត្រូវការ key ដើម្បីបកប្រែ (SRT ខ្មែរដែលមានស្រាប់ មិនត្រូវការទេ)")
        else:
            n = len(backend.parse_keys(key))
            more = f" · {n} key (ប្តូរខ្លួនឯងពេលមានបញ្ហា)" if n > 1 else ""
            if key.upper().startswith("AT1-"):
                who, more = "✓ ម៉ាស៊ីនបកប្រែរបស់កម្មវិធី (តាម License) — មិនចាំបាច់មាន key", ""
            elif backend._custom_url() and not all(k.startswith(("AIza", "bayon_sk_"))
                                                   for k in backend.parse_keys(key)):
                who = (f"✓ Gemini Router ក្នុងកម្មវិធី — {gemini_direct.status_text()}" if backend.ROUTER_DIRECT
                       else f"✓ Server ផ្ទាល់ខ្លួន — {backend.OPENAI_BASE_URL}")
            elif backend._custom_url():  # មាន Base URL តែ key ជា Bayon/Google → មិនទៅ Server ទេ
                who = ("⚠ មាន Server ផ្ទាល់ខ្លួន តែ key ជា Bayon/Google → បកប្រែតាម Bayon/Google · "
                       "ចង់ប្រើ Server សូមដាក់ key sk-… ដែលម្ចាស់ផ្តល់ឱ្យ")
            elif self._uses_openai():
                used = backend.usage_text()
                who = (f"✓ OpenAI (ChatGPT) — {backend.openai_model_label(sp.model.currentData() or backend.OPENAI_DEFAULT_MODEL)}"
                       " · Whisper ស្តាប់ · ភេទតាម pitch" + (f"\n📊 វគ្គនេះ: {used}" if used else ""))
            else:
                who = "✓ Bayon Gateway — Gemini 3.8 Flash" if backend.is_gateway_key(key) else "✓ Gemini API (Google)"
            sp.key_state.setText(who + more)

    def _simple_start(self):
        sp = self.simple_page
        dlg = getattr(self, "setup_dlg", None)
        if dlg and not dlg.finished:  # កំពុងរៀបចំកុំព្យូទ័រ → បង្ហាញផ្ទាំងវិញ
            dlg.show()
            dlg.raise_()
            return sp.headline.setText("🛠 កំពុងរៀបចំកុំព្យូទ័រ (ម្តងគត់) — សូមរង់ចាំឱ្យចប់សិន")
        if self.busy or sp.running() or not self._check_ffmpeg():
            return
        stories = sp.stories()
        if not stories:
            return sp.headline.setText("⚠ សូមទម្លាក់ Folder រឿងជាមុនសិន")
        asr = sp.asr.currentData()
        if asr in ("whisper", "gemini"):
            if not whisper_mod.installed():
                if QMessageBox.question(self, "ដំឡើង Whisper",
                                        "ការស្តាប់សំឡេង (Whisper turbo) ត្រូវដំឡើងម្តង (~100 MB)។\n"
                                        "Model (~1.6 GB) នឹងទាញយកពេលប្រើលើកដំបូង។\n\nដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
                    return
                return self._simple_install(lambda on_line: whisper_mod.pip_install(whisper_mod.WHISPER_PACKAGES, on_line),
                                            "Whisper", self._simple_start)
        elif asr == "gemini_only":  # Gemini ស្តាប់ផ្ទាល់ — ត្រូវការ server ដែលទទួលសំឡេង (Relay / Bayon / Google)
            key = self.gemini_key()
            if key and not backend.hears_audio(key):
                sp.show_settings()
                return sp.headline.setText("⚠ Server ផ្ទាល់ខ្លួនមិនស្តាប់សំឡេង — ជ្រើស 🤖 Whisper + Gemini ឬប្រើ key Relay/Bayon/Google")
        elif not funasr_mod.installed():
            if QMessageBox.question(self, "ដំឡើង SenseVoice",
                                    "ការស្តាប់សំឡេង (SenseVoice — លឿនបំផុត) ត្រូវដំឡើងម្តង (~300 MB)។\n"
                                    "Model (~1 GB) នឹងទាញយកពេលប្រើលើកដំបូង។\n\nដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
                return
            return self._simple_install(lambda on_line: whisper_mod.pip_install(funasr_mod.PACKAGES, on_line),
                                        "SenseVoice", self._simple_start)
        novocal = sp.novocal.isChecked()
        if (novocal or (sp.clean_voice.isChecked() and not perf.fast())) and not vocal_remove.installed():
            if QMessageBox.question(self, "ដំឡើងមុខងារលុបការនិយាយ",
                                    "លុបសំឡេងនិយាយ (រក្សាភ្លេង) ត្រូវដំឡើង Demucs ម្តង (~100 MB)។\n\n"
                                    "ដំឡើងឥឡូវនេះ?") != QMessageBox.Yes:
                return
            return self._simple_install(vocal_remove.install, "Demucs", self._simple_start)
        if not getattr(self, "_gpu_auto_tried", False) and self._gpu_missing(asr, novocal):
            self._gpu_auto_tried = True  # ម្តងក្នុងមួយដង — បរាជ័យ (គ្មានអ៊ីនធឺណិត) → ប្រើ CPU បន្ត
            return self._gpu_fix(then=self._simple_start)
        key = self.gemini_key()
        need_tr = [st for st in stories if not self._has_khmer_srt(st)]
        if need_tr and not key:
            sp.show_settings()  # ការកំណត់លាក់ → បើកឲ្យឃើញប្រអប់ key
            sp.key.setFocus()
            return sp.headline.setText(f"⚠ រឿង {len(need_tr)} ត្រូវបកប្រែ — សូមបញ្ចូល Bayon key (⚙ ការកំណត់)")
        gdrive = None
        if sp.gd_on.isChecked():
            if not sp.gd_url.text().strip() or not sp.gd_secret.text():
                sp.show_settings()
                sp.gd_url.setFocus()
                return sp.headline.setText("⚠ ☁ Google Drive: សូមបញ្ចូល Link និងពាក្យសម្ងាត់ (⚙ ការកំណត់)")
            gdrive = (sp.gd_url.text().strip(), sp.gd_secret.text(), self._gd_sub())
        use_brand = sp.use_brand.isChecked()
        overlays = self.overlays() if use_brand else []
        ads = self.ads_spec() if use_brand else None
        if use_brand and not self.confirm_overlays([(os.path.basename(st["folder"]), st["videos"][0]) for st in stories],
                                                   overlays, ads, use_ads=bool(ads)):
            return
        dub = self.voice_settings()
        dub.update(engine="edge", voice=sp.voice.currentData(), auto_gender=True, api_key="",
                   voice_female="km-KH-SreymomNeural", voice_male="km-KH-PisethNeural",  # ស្រី/ប្រុស តាម Gemini
                   fit=self.fit.isChecked(), max_speed=self.max_speed.value(), format="mp3",
                   workers=max(self.workers.value(), 48))  # Edge ស្របគ្នា 48 → លឿនបំផុតដែលនៅតែស្ថិតស្ថេរ
        part_sec = sp.part.value() * 60
        # Server ផ្ទាល់ខ្លួន → model ដែលជ្រើស · Relay/Bayon/Google → 3.8 Flash
        model = (sp.model.currentData() if self._uses_router() or self._uses_openai() else None) or "gemini-3.8-flash"
        # Auto: លទ្ធផលរៀបតាមថ្ងៃ — Output/2026-11-20/<រឿង>_dub_…/ (ឈ្មោះ Folder ឆ្នាំ-ខែ-ថ្ងៃ → តម្រៀបតាមឈ្មោះ = តាមថ្ងៃ)
        day_dir = os.path.join(OUTPUT_DIR, time.strftime("%Y-%m-%d"))
        os.makedirs(day_dir, exist_ok=True)
        opts = {"key": key, "model": model, "engine": asr, "gpu": True, "lang": sp.lang.currentData(),
                "dub": dub, "dub_setup": backend._dub_setup, "safe_name": backend.safe_name, "out_dir": day_dir,
                "orig_volume": 1.0 if novocal else 0.0 if sp.mute.isChecked() else self.orig_volume.value() / 100,
                "novocal": novocal, "clean_voice": (sp.clean_voice.isChecked() and not perf.fast()), "merge": sp.merge.isChecked(),
                "duck": sp.duck.currentIndex() if novocal or not sp.mute.isChecked() else 0,
                "part_sec": part_sec, "overlays": overlays, "ads": ads, "blur": sp.blur.spec(),
                # Upload វីដេអូពេញ → ត្រូវការ _full.mp4 ពេលកាត់ជាផ្នែក
                "keep_full": part_sec > 0 and (self.keep_full.isChecked() or bool(gdrive)),
                "gdrive": gdrive}
        self.simple_pipe = auto_pipeline.Pipeline(stories, opts)
        self.set_busy(True)
        self._log(f"✨ Simple Auto — {len(stories)} រឿង")
        sp.attach(self.simple_pipe)
        self.simple_pipe.start()
        self._simple_watch = QTimer(self)
        self._simple_watch.timeout.connect(self._simple_poll)
        self._simple_watch.start(500)

    @staticmethod
    def _has_khmer_srt(story):
        for srt in story["srts"][:1]:
            try:
                with open(srt, encoding="utf-8-sig", errors="replace") as f:
                    if re.search(r"[\u1780-\u17ff]", f.read(4000)):
                        return True
            except OSError:
                pass
        return False

    def _simple_poll(self):
        p = self.simple_pipe
        while p.log:
            _, msg = p.log.pop(0)
            self._log(f"   {msg}")
            self._file_log(msg)
        if p.opts.get("gdrive"):  # រឿងនីមួយៗរួច → Upload ភ្លាម (មិនរង់ចាំរឿងផ្សេង)
            for st in p.state:
                if st["status"] == "done" and st.get("full_file") and not st.get("gd_queued"):
                    st["gd_queued"] = True
                    for path in st.get("full_files") or [st["full_file"]]:  # មិន Merge → វីដេអូមួយក្នុងមួយ Part
                        self._gd_add(path, *p.opts["gdrive"])
        if p.finished:
            self._simple_watch.stop()
            self.set_busy(False)
            done = sum(st["status"] == "done" for st in p.state)
            self._log(f"✨ Simple Auto ចប់ — ✓ {done}/{len(p.state)} · {fmt_dur(time.time() - p.t0)}")
            if backend.usage_text():
                self._log(f"   📊 OpenAI វគ្គនេះ: {backend.usage_text()}")
                self._simple_key_state()
            failed = [st for st in p.state if st["status"] == "failed"]
            for st in failed:
                self._file_log(f"✕ {st['name']} [{st.get('stage')}]\n{st.get('trace') or st['msg']}")
            if failed:  # បង្ហាញមូលហេតុពិត (អេក្រង់ LCD តូចពេក កាត់អក្សរ)
                self.simple_page.sub.setText(f"✕ {failed[0]['msg'][:120]}")
                box = QMessageBox(QMessageBox.Warning, "រឿងខ្លះបរាជ័យ",
                                  "\n\n".join(f"✕ {st['name']}\n{st['msg']}" for st in failed[:5]) +
                                  f"\n\nកំណត់ត្រាលម្អិត (ផ្ញើឱ្យអ្នកជួសជុល):\n{self._log_path()}", parent=self)
                btn_log = box.addButton("📂 បើកកំណត់ត្រា", QMessageBox.ActionRole)
                box.addButton(QMessageBox.Ok)
                box.exec_()
                if box.clickedButton() is btn_log:
                    reveal(self._log_path())
            outs = [st["out"] for st in p.state if st.get("out")]
            if outs:
                self.last_result = outs[-1]
            self.refresh_files()

    # ================= ☁ Google Drive =================

    @staticmethod
    def _gd_sub():
        """Folder រងលើ Drive តាមឈ្មោះកុំព្យូទ័រ/អ្នកប្រើ — ម្ចាស់ដឹងថាមិត្តភក្តិណា Upload"""
        return f"{os.environ.get('USERNAME', 'user')} @ {os.environ.get('COMPUTERNAME', 'PC')}"

    def _gd_test(self):
        sp = self.simple_page
        url, secret = sp.gd_url.text().strip(), sp.gd_secret.text()
        if not url or not secret:
            return sp.gd_state.setText("⚠ សូមបញ្ចូល Link និងពាក្យសម្ងាត់")
        sp.gd_state.setText("⏳ កំពុងសាកភ្ជាប់...")
        sp.btn_gd_test.setEnabled(False)
        worker = Worker(lambda: gdrive.check(url, secret))

        def end(text):
            sp.btn_gd_test.setEnabled(True)
            sp.gd_state.setText(text)
        worker.done.connect(lambda _: end("✓ ភ្ជាប់ Google Drive បាន — វីដេអូនឹង Upload ទៅ Folder របស់អ្នក"))
        worker.failed.connect(lambda e: end(f"✕ {e.strip().splitlines()[-1][:200]}"))
        self._start_worker(worker)

    def _gd_add(self, path, url, secret, sub):
        if not getattr(self, "uploader", None):
            self.uploader = gdrive.Uploader()
            self._gd_timer = QTimer(self)
            self._gd_timer.timeout.connect(self._gd_poll)
        self.uploader.add(path, url, secret, sub)
        self._gd_timer.start(300)
        self._log(f"☁ ដាក់ក្នុងជួរ Upload: {os.path.basename(path)}")

    def _gd_poll(self):
        u, sp = self.uploader, self.simple_page
        cur = u.current
        if cur and cur["total"]:
            mb = f"{cur['done'] / 2 ** 20:,.0f}/{cur['total'] / 2 ** 20:,.0f} MB"
            speed = f" · {cur['speed'] / 2 ** 20:.1f} MB/s" if cur["speed"] else ""
            more = f" (+{u.pending - 1})" if u.pending > 1 else ""
            self.sysbar.set_upload(cur["done"] / cur["total"], f"☁ {cur['name'][:28]}{more}  {mb}{speed}")
        elif u.busy():
            self.sysbar.set_upload(-1, "☁ កំពុងភ្ជាប់ Google Drive...")
        while u.events:
            kind, name, msg = u.events.pop(0)
            text = f"☁ Upload រួច: {name} ({msg})" if kind == "done" else f"☁ Upload មិនបាន: {name} — {msg}"
            self._log(text)
            self._file_log(text)
            sp.gd_state.setText(("✓ " if kind == "done" else "✕ ") + text[2:])
            if not self.simple_page.running():
                sp.sub.setText(text)
        if not u.busy():
            self._gd_timer.stop()
            self.sysbar.set_upload(None)

    @staticmethod
    def _log_path():
        return os.path.join(whisper_mod.DATA_DIR, "logs", "auto.log")

    def _file_log(self, text):
        """កំណត់ត្រា Auto ទៅឯកសារ — មិត្តភក្តិផ្ញើមកបាន ពេលមានបញ្ហា (រក្សាតែ ~1 MB ចុងក្រោយ)"""
        path = self._log_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
                with open(path, encoding="utf-8", errors="replace") as f:
                    keep = f.read()[-300_000:]
                with open(path, "w", encoding="utf-8") as f:
                    f.write(keep)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] v{updater.local_version()} {text}\n")
        except OSError:
            pass

    def _simple_stop(self):
        if getattr(self, "simple_pipe", None):
            self.simple_pipe.stop.set()
            self.simple_page.btn_stop.setEnabled(False)
            self.simple_page.headline.setText("■ កំពុងបញ្ឈប់... (រង់ចាំជំហានបច្ចុប្បន្នចប់)")

    # ================= GPU =================

    def _gpu_check(self):
        """ពិនិត្យនៅខាងក្រោយ: មានកាត NVIDIA? encoder វីដេអូណាដែលប្រើបាន? (nvidia-smi/ffmpeg ចំណាយពេល)"""
        sp = self.simple_page
        if not getattr(self, "_gpu_hooked", False):
            self._gpu_hooked = True
            sp.asr.currentIndexChanged.connect(self._gpu_status)
            sp.novocal.toggled.connect(self._gpu_status)

        def show(result):
            self.has_nvidia, enc = result
            self.sysbar.set_status(enc=enc, driver=overlay.NVENC_DRIVER)
            if overlay.NVENC_DRIVER and enc != "h264_nvenc":
                self._log(f"⚠ NVENC (encode វីដេអូលើកាត NVIDIA) ត្រូវការ driver ≥ {overlay.NVENC_DRIVER} — "
                          f"ឥឡូវប្រើ {enc} · សូម Update Driver NVIDIA ដើម្បីឱ្យលឿនជាងនេះ")
            self._gpu_status()
        worker = Worker(lambda: (whisper_mod.has_nvidia(), overlay.pick_encoder()))
        worker.done.connect(show)
        self._start_worker(worker)

    def _gpu_missing(self, asr, novocal):
        """ជំហានដំឡើងដែលនៅខ្វះ ដើម្បីឱ្យ AI ប្រើ GPU (ទទេ = ប្រើ GPU រួចហើយ ឬគ្មានកាត NVIDIA)"""
        if not getattr(self, "has_nvidia", None):
            return []
        steps = []
        if asr in ("whisper", "gemini") and whisper_mod.installed() and not whisper_mod.gpu_ready():
            steps.append(lambda on_line: whisper_mod.pip_install(whisper_mod.GPU_PACKAGES, on_line))
        if ((asr not in ("whisper", "gemini", "gemini_only") and funasr_mod.installed())
                or (novocal and vocal_remove.installed())) and not funasr_mod.gpu_ready():
            steps.append(funasr_mod.ensure_gpu_torch)
        return steps

    def _gpu_status(self):
        sp = self.simple_page
        nv = getattr(self, "has_nvidia", None)
        if nv is None:
            return
        missing = self._gpu_missing(sp.asr.currentData(), sp.novocal.isChecked())
        self.sysbar.set_status(ai="fixable" if missing else "gpu" if nv else "cpu")

    def _gpu_fix(self, then=None):
        sp = self.simple_page
        if self.busy or sp.running():
            return
        if not getattr(self, "has_nvidia", None):
            return sp.headline.setText("💻 កុំព្យូទ័រនេះគ្មានកាត NVIDIA — AI ប្រើ CPU (Encode វីដេអូនៅតែប្រើ GPU បើមាន)")
        steps = self._gpu_missing(sp.asr.currentData(), sp.novocal.isChecked())
        if not steps:
            return self._gpu_status()

        def install(on_line):
            for step in steps:
                step(on_line)

        def after():
            self._gpu_status()
            if then:
                then()
        self._simple_install(install, "GPU · NVIDIA CUDA (~1.5–2.5 GB ម្តងគត់)", after)

    def _poll_device(self):
        """ការងារ AI ដែលកំពុងដំណើរការ ប្រើ GPU ឬ CPU ពិតប្រាកដ"""
        dev = None
        try:
            jobs = list(srt_dub.jobs.values())
        except RuntimeError:  # thread ផ្សេងកំពុងបន្ថែម job
            return
        for job in jobs:
            if job.get("status") in ("load", "running") and job.get("device"):
                dev = job["device"]
                if "cuda" in dev:
                    break
        self.sysbar.set_active(dev)

    def _simple_install(self, install, label, then):
        """pip install ពេលនៅ Simple mode — បង្ហាញវឌ្ឍនភាពលើផ្ទាំង Simple"""
        sp, last = self.simple_page, {"line": ""}
        sp.btn_go.setEnabled(False)
        poll = QTimer(self)

        def tick():
            prog = whisper_mod.pip_progress
            if prog and prog["total"]:  # កំពុងទាញយក → % និង MB
                frac = prog["done"] / prog["total"]
                size = f"{prog['done'] / 2 ** 20:,.0f}/{prog['total'] / 2 ** 20:,.0f} MB"
                sp.headline.setText(f"⬇ ទាញយក {prog['name']} {frac * 100:.0f}% · {size}")
                self.sysbar.set_download(frac, f"⬇ {prog['name']}  {size}")
            else:
                sp.headline.setText(f"⏳ កំពុងដំឡើង {label}... {last['line'][:70]}")
                self.sysbar.set_download(-1, f"⏳ {label}")
        poll.timeout.connect(tick)
        poll.start(400)

        def finish(ok, err=""):
            poll.stop()
            self.sysbar.set_download(None)
            self.set_busy(False)
            sp.btn_go.setEnabled(True)
            if ok:
                sp.headline.setText(f"✓ ដំឡើង {label} រួចរាល់")
                then()
            else:
                sp.headline.setText(f"✕ ដំឡើងមិនបាន: {err[-150:]}")
        self.set_busy(True)
        worker = Worker(lambda: install(lambda line: last.__setitem__("line", line)))
        worker.done.connect(lambda _: finish(True))
        worker.failed.connect(lambda e: finish(False, e))
        self._start_worker(worker)

    # ================= Update =================

    def _about(self):
        box = QMessageBox(self)
        box.setWindowTitle("អំពីកម្មវិធី")
        text = f"Mr.Reach Dubber Ultimate  v{updater.local_version()}"
        change = None
        if licensing.enabled():
            _, info, _ = licensing.status()
            text += f"\n\nLicense: {licensing.describe(info)}"
            if not (info or {}).get("owner"):
                change = box.addButton("🔑 ប្តូរ Key", QMessageBox.ActionRole)
        box.setText(text)
        box.addButton(QMessageBox.Ok)
        box.exec_()
        if change is not None and box.clickedButton() is change:
            ActivationDialog(self).exec_()

    def _check_revoked(self):
        """ទាញបញ្ជី key ដែលត្រូវដកសិទ្ធិពី GitHub — បើ key នេះត្រូវដកសិទ្ធិ បិទកម្មវិធី"""
        if not licensing.enabled() or licensing.is_owner():
            return

        def done(_):
            ok, _, error = licensing.status()
            if not ok and not self.busy:
                QMessageBox.critical(self, "License", error)
                self._save_settings()
                QApplication.quit()

        worker = Worker(licensing.fetch_revoked)
        worker.done.connect(done)
        worker.failed.connect(lambda e: None)  # គ្មាន Internet → ពិនិត្យលើកក្រោយ
        self._start_worker(worker)

    def check_update(self, silent=True):
        """silent=True — ពេលបើកកម្មវិធី: បង្ហាញតែពេលមាន Update ថ្មីប៉ុណ្ណោះ"""
        if not updater.load_config():
            if not silent:
                QMessageBox.information(self, "Update", "កម្មវិធីនេះមិនទាន់ភ្ជាប់ទៅ GitHub ទេ។\n"
                                                        "(ម្ចាស់កម្មវិធីត្រូវដំណើរការ publish_update.bat ជាមុន)")
            return
        worker = Worker(updater.check)
        worker.done.connect(lambda info: self._update_found(info, silent))
        worker.failed.connect(lambda e: None if silent else QMessageBox.warning(self, "Update", e))
        self._start_worker(worker)
        if not silent:
            self.set_status("កំពុងពិនិត្យ Update...")

    def _update_found(self, info, silent):
        if not info["available"]:
            if not silent:
                self.set_status(f"កម្មវិធីនេះជាកំណែចុងក្រោយហើយ (v{info['current']})")
                QMessageBox.information(self, "Update", f"អ្នកកំពុងប្រើកំណែចុងក្រោយហើយ (v{info['current']})។")
            return
        if silent:  # Update ស្វ័យប្រវត្តិ: ទាញយកនៅខាងក្រោយ → បើកឡើងវិញពេលទំនេរ
            if updater.is_dev_copy():
                return self.set_status(f"🔔 GitHub មាន v{info['latest']} (ថតម្ចាស់ — មិន Update ស្វ័យប្រវត្តិ)")
            return self._auto_update(info)
        if self.busy:
            self.set_status(f"🔔 មាន Update v{info['latest']} — នឹងសួរម្តងទៀតពេលការងារចប់ (ជំនួយ → ពិនិត្យ Update)")
            return
        notes = info["notes"] or "—"
        answer = QMessageBox.question(
            self, "មាន Update ថ្មី",
            f"កំណែថ្មី v{info['latest']} (អ្នកកំពុងប្រើ v{info['current']})\n\n"
            f"អ្វីដែលថ្មី:\n{notes}\n\n"
            f"ឯកសារដែលត្រូវទាញយក: {len(info['changed'])}\n\nUpdate ឥឡូវនេះ?")
        if answer == QMessageBox.Yes:
            self._install_update(info)

    def _fix_edge_version(self):
        """edge-tts ចាស់ → Microsoft ឆ្លើយ 403 គ្រប់ពេល · upgrade នៅខាងក្រោយ ហើយផ្ទុកឡើងវិញ"""
        if not backend.edge_outdated():
            return
        old = backend.edge_tts.__version__
        self._log(f"🔧 Edge TTS v{old} ចាស់ពេក (Microsoft បដិសេធ) — កំពុង Update...")
        spec = "edge-tts>=" + ".".join(map(str, backend.EDGE_MIN_VERSION))
        worker = Worker(lambda: (whisper_mod.pip_install([spec, "--upgrade"]), backend.reload_edge_tts())[1])
        worker.done.connect(lambda v: self._log(f"✅ Edge TTS v{old} → v{v} — ប្រើបានហើយ"))
        worker.failed.connect(lambda e: self._log(f"⚠ Update Edge TTS មិនបាន: {e[-200:]}"))
        self._edge_fix_worker = worker
        worker.start()

    @staticmethod
    def _apply_update(info):
        count = updater.download_and_apply(info)
        if "requirements.txt" in info["changed"]:  # library ថ្មី
            subprocess.run([whisper_mod._python(), "-m", "pip", "install", "-q", "-r",
                            os.path.join(updater.APP_DIR, "requirements.txt")],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return count

    def _auto_update(self, info):
        """ទាញយកនៅខាងក្រោយ (មិនរំខានការងារកំពុងដំណើរការ) ហើយបើកឡើងវិញពេលកម្មវិធីទំនេរ"""
        if getattr(self, "_auto_updating", False):
            return
        self._auto_updating = True
        self._log(f"🔄 កំពុង Update ស្វ័យប្រវត្តិ v{info['current']} → v{info['latest']}...")
        worker = Worker(lambda: self._apply_update(info))

        def done(count):
            self._auto_updating = False
            self._log(f"✅ Update v{info['latest']} រួចរាល់ ({count} ឯកសារ)")
            self._update_ready = info["latest"]
            self._idle_timer = QTimer(self)
            self._idle_timer.timeout.connect(self._restart_when_idle)
            self._idle_timer.start(2000)

        def failed(e):
            self._auto_updating = False
            self._log(f"⚠ Update ស្វ័យប្រវត្តិមិនបាន: {e[-200:]} — នឹងព្យាយាមម្តងទៀតពេលក្រោយ")
        worker.done.connect(done)
        worker.failed.connect(failed)
        self._start_worker(worker)

    def _restart_when_idle(self):
        if self.busy or any(getattr(self, a, False) for a in ("batch_active", "brand_active", "vsrt_active", "srtq_active")):
            return  # រង់ចាំការងារចប់សិន (កុំសរសេរជាន់សារវឌ្ឍនភាព)
        self._idle_timer.stop()
        box = QMessageBox(self)
        box.setWindowTitle("Update រួចរាល់")
        box.setIcon(QMessageBox.Information)
        now = box.addButton("🔄 បើកឡើងវិញឥឡូវ", QMessageBox.AcceptRole)
        box.addButton("ពេលក្រោយ", QMessageBox.RejectRole)
        left = [10]

        def tick():
            box.setText(f"កម្មវិធីបាន Update ទៅ v{self._update_ready} ហើយ។\n\n"
                        f"នឹងបើកឡើងវិញដោយស្វ័យប្រវត្តិក្នុង {left[0]} វិនាទី...")
            if left[0] <= 0:
                countdown.stop()
                box.done(0)
                self._restart()
            left[0] -= 1
        countdown = QTimer(box)
        countdown.timeout.connect(tick)
        tick()
        countdown.start(1000)
        box.exec_()
        countdown.stop()
        if box.clickedButton() is now:
            self._restart()
        else:
            self.set_status(f"✅ Update v{self._update_ready} — នឹងប្រើពេលបើកកម្មវិធីលើកក្រោយ")

    def _install_update(self, info):
        self.begin_stages(f"Update v{info['current']} → v{info['latest']}", ["ទាញយក", "ដំឡើង"])
        self.enter_stage("ទាញយក")

        def work():
            return self._apply_update(info)

        def done(count):
            self.enter_stage("ដំឡើង")
            self.set_result(None, f"Update រួចរាល់ — v{info['latest']} ({count} ឯកសារ)")
            if QMessageBox.question(self, "Update រួចរាល់",
                                    f"បាន Update ទៅ v{info['latest']} ហើយ។\n"
                                    "បើកកម្មវិធីឡើងវិញឥឡូវនេះ?") == QMessageBox.Yes:
                self._restart()
        self.run_sync(work, "កំពុងទាញយក Update...", done)

    def _restart(self):
        self._save_settings()
        self.busy = False
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=updater.APP_DIR,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        QApplication.quit()

    def closeEvent(self, event):
        if self.studio_page.running() and QMessageBox.question(
                self, "Dub Studio", "Dub Studio កំពុងដំណើរការ។ បិទកម្មវិធីមែនទេ?") != QMessageBox.Yes:
            event.ignore()
            return
        if self.busy and QMessageBox.question(
                self, "កំពុងដំណើរការ", "ការងារកំពុងដំណើរការ។ បិទកម្មវិធី ហើយបោះបង់ការងារនេះ?") != QMessageBox.Yes:
            event.ignore()
            return
        up = getattr(self, "uploader", None)
        if up and up.busy() and QMessageBox.question(
                self, "កំពុង Upload", f"កំពុង Upload ទៅ Google Drive ({up.pending} វីដេអូ)។\n"
                                      "បិទឥឡូវ → Upload ឈប់ (វីដេអូនៅក្នុងថត Output ដដែល)។ បិទមែនទេ?") != QMessageBox.Yes:
            event.ignore()
            return
        self._save_settings()
        funasr_mod.stop_servers()  # process SenseVoice/Paraformer ដែលកំពុងរង់ចាំ
        if backend.ROUTER_DIRECT:
            gemini_direct.stop(timeout=10)  # បិទ Chrome profile របស់ Router
        self.studio_page.shutdown()
        event.accept()


def _excepthook(exc_type, exc, tb):
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    with open(os.path.join(backend.BASE_DIR, "gui_error.log"), "a", encoding="utf-8") as f:
        f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
    QMessageBox.critical(None, "កំហុស", f"{exc}\n\n(លម្អិតក្នុង gui_error.log)")


def setup_font(qt_app):
    # Kantumruy Pro — ផ្ទុកពីថត fonts/ ដើម្បីឱ្យដំណើរការសូម្បីតែលើកុំព្យូទ័រដែលមិនបានដំឡើង font នេះ
    fonts_dir = os.path.join(backend.BASE_DIR, "fonts")
    if os.path.isdir(fonts_dir):
        for f in os.listdir(fonts_dir):
            if f.lower().endswith((".ttf", ".otf")):
                QFontDatabase.addApplicationFont(os.path.join(fonts_dir, f))
    # Kantumruy Pro គ្មាន emoji និងសញ្ញាខ្លះ (→ ▶ 🔇) → កំណត់ font បម្រុងឱ្យច្បាស់
    font = QFont()
    font.setFamilies(["Kantumruy Pro", "Khmer UI", "Segoe UI", "Segoe UI Symbol", "Segoe UI Emoji"])
    font.setPointSize(10)
    softzoom.font(font)  # អេក្រង់តូចនៅ Windows 100% → បង្រួមដោយ font (មិនមែន devicePixelRatio)
    qt_app.setFont(font)
    return font


APP_SUB = "បកប្រែ · បញ្ចូលសំឡេង · កាត់វីដេអូ — ក្នុងមួយចុច ✨"
UI_SCALES = [("auto", "🔍 Auto (តាមអេក្រង់)"), ("70", "70%"), ("80", "80%"), ("90", "90%"), ("100", "100%"),
             ("110", "110%"), ("125", "125%")]
DESIGN_SIZE = (1840, 860)  # ទំហំដែល UI ទាំងអស់ត្រូវការ (px ឡូជីខល · ទំព័រ Dub Studio ធំជាងគេ) — Auto ប្តូរឱ្យសមអេក្រង់
AUTO_RANGE = (0.6, 1.25)  # Auto: បង្រួមដល់ 60% លើអេក្រង់តូច · ពង្រីកដល់ 125% លើអេក្រង់ធំ
TITLE_BAR = 32  # កម្ពស់របារចំណងជើង Windows (មិនប្តូរតាម UI scale)


def design_size():
    """ទំហំដែល UI ត្រូវការ — តម្លៃដែលវាស់ពីបង្អួចពិតលើកមុន (ui_need) បើវាធំជាង DESIGN_SIZE (ឧ. ភាសា / font ផ្សេង)"""
    w, h = DESIGN_SIZE
    try:
        sw, sh = (float(v) for v in str(QSettings("KhmerTTS", "Studio").value("ui_need", "")).split("x"))
        if sw <= w * 1.4 and sh <= h * 1.4:  # តម្លៃមិនសមហេតុផល → មិនយក
            w, h = max(w, sw), max(h, sh)
    except (ValueError, TypeError):
        pass
    return w, h


def _work_area():
    """ផ្ទៃអេក្រង់ដែលប្រើបាន (គ្មាន taskbar) ជា px ឡូជីខល (បន្ទាប់ពី Windows Scale) — មុនបង្កើត QApplication"""
    try:
        import ctypes

        class Rect(ctypes.Structure):
            _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
        user32 = ctypes.windll.user32
        r = Rect()
        if not user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
            return None
        k = 96 / (user32.GetDpiForSystem() or 96)  # process មិនទាន់ DPI-aware → 96 (តម្លៃជាឡូជីខលស្រាប់)
        return (r.r - r.l) * k, (r.b - r.t) * k
    except Exception:  # noqa: BLE001
        return None


def system_scale():
    """Windows Scale ពិត (1.0 = 100% · 1.5 = 150%) — ដំណើរការទាំងពេល process មិនទាន់ DPI-aware (មុនបង្កើត QApplication)"""
    try:
        import ctypes
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        dc = user32.GetDC(0)
        virt, real = gdi32.GetDeviceCaps(dc, 8), gdi32.GetDeviceCaps(dc, 118)  # HORZRES · DESKTOPHORZRES
        user32.ReleaseDC(0, dc)
        k = round((real / virt if virt and real else 1.0) * ((user32.GetDpiForSystem() or 96) / 96), 2)
        return k if 0.9 <= k <= 5 else 1.0
    except Exception:  # noqa: BLE001
        return 1.0


def scale_plan(choice):
    """→ (QT_SCALE_FACTOR, soft zoom) · Qt5 គូរខុសពេល devicePixelRatio សរុប < 1 (អេក្រង់តូច Windows 100%)
    → ទុក devicePixelRatio = 1 ហើយបង្រួមផ្នែកដែលនៅសល់ដោយ softzoom (font / stylesheet / ទំហំថេរ)"""
    want, sys_k = ui_scale(choice), system_scale()
    if want * sys_k >= 0.999:
        return want, 1.0
    return 1.0 / sys_k, want * sys_k


def ui_scale(choice):
    """កត្តាទំហំ UI: Auto = ទំហំដែល UI ទាំងអស់សមល្មមពេញអេក្រង់ (បង្រួមលើអេក្រង់តូច · ពង្រីកលើអេក្រង់ធំ)"""
    if choice and choice != "auto":
        try:
            return min(max(int(choice) / 100, 0.5), 2.0)
        except ValueError:
            pass
    area = _work_area()
    if not area:
        return 1.0
    w, h = design_size()
    fit = min(area[0] / w, (area[1] - TITLE_BAR) / h)
    return max(AUTO_RANGE[0], min(AUTO_RANGE[1], int(fit * 100) / 100))


def setup_scaling(choice):
    """ត្រូវហៅមុនបង្កើត QApplication — ប្រើ Windows Scale ពិត (150% = 1.5, មិនបង្គត់ទៅ 2) × ទំហំ UI"""
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    if hasattr(QApplication, "setHighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    factor, soft = scale_plan(choice)
    os.environ["QT_SCALE_FACTOR"] = f"{factor:.3f}"
    os.environ["AITEAM1_UI_SCALE"] = f"{factor * soft:.3f}"  # scale ដែលចង់បាន (QT × soft) — សម្រាប់ចងចាំទំហំបង្អួច
    softzoom.install(soft)


def main():
    updater.apply_pending()  # ឯកសារ Update ដែលមិនទាន់បានដាក់ពីលើកមុន
    threading.Thread(target=backend.clean_temp, daemon=True).start()  # Folder បណ្តោះអាសន្នចាស់ៗ (អាចដល់រាប់សិប GB)
    ffmpeg_setup.add_to_path()  # ffmpeg ដែលកម្មវិធីបានទាញយក
    sys.excepthook = _excepthook
    setup_scaling(QSettings("KhmerTTS", "Studio").value("ui_scale", "auto"))
    try:  # taskbar បង្ហាញ icon របស់កម្មវិធី (មិនមែន icon Python)
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AITeam1.App")
    except Exception:  # noqa: BLE001
        pass
    qt_app = QApplication(sys.argv)
    perf.ui_first()  # UI មានអាទិភាពលើ ffmpeg / Whisper → មិនគាំងពេល CPU ពេញ
    perf.apply(QSettings("KhmerTTS", "Studio").value("perf_level", "auto"))  # មុនបង្កើត UI (ចលនា)
    i18n.install(qt_app)  # English version (ភាសា = en) — បកប្រែអក្សរ UI ពេលបង្ហាញ
    icon = os.path.join(backend.BASE_DIR, "icon.ico")
    if os.path.isfile(icon):
        qt_app.setWindowIcon(QIcon(icon))
    qt_app.setStyle("Fusion")
    setup_font(qt_app)
    theme.apply(qt_app, QSettings("KhmerTTS", "Studio").value("theme", "vector"))
    if not ensure_license():
        return
    window = MainWindow()
    if window.auto_scale_refit():  # UI ត្រូវការកន្លែងច្រើនជាងដែលគិត → បើកឡើងវិញម្តង ជាមួយ scale ត្រឹមត្រូវ
        os.environ["AITEAM1_RESCALED"] = "1"
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=updater.APP_DIR,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
    window.show_fitted()
    sys.exit(qt_app.exec_())


if __name__ == "__main__":
    main()
