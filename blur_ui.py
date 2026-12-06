"""🌫 Blur text — ប៊ូតុងរួមសម្រាប់ទំព័រ Auto និង Logo & Ads (Dub Studio មានប៊ូតុងផ្ទាល់ខ្លួន)
ចុច → បើកស៊ុមវីដេអូ → គូរប្រអប់លើអក្សរ (Subtitle / Logo / Watermark ដើម) → វីដេអូ Export ព្រិលតំបន់នោះ
ប្រអប់ = ប្រភាគនៃស៊ុម (x, y, w, h) → ប្រើបានគ្រប់ទំហំវីដេអូ · ចងចាំក្នុង QSettings (key)"""
import json
import os
import subprocess
import tempfile

from PyQt5.QtCore import pyqtSignal, Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QMessageBox, QPushButton

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TMP = os.path.join(tempfile.gettempdir(), "aiteam1_blur")


def duration(video):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                             capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=30).stdout
        return max(float(out.strip() or 0), 0.0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def grab_frame(video, at):
    """ស៊ុមវីដេអូត្រង់វិនាទី at → QPixmap ឬ None"""
    os.makedirs(_TMP, exist_ok=True)
    out = os.path.join(_TMP, "frame.jpg")
    try:
        os.remove(out)
    except OSError:
        pass
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(at, 0):.2f}", "-i", video,
                        "-frames:v", "1", "-q:v", "3", out], capture_output=True, creationflags=_NO_WINDOW, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    pix = QPixmap(out)
    return None if pix.isNull() else pix


class BlurButton(QPushButton):
    """get_video() → វីដេអូដែលយកស៊ុមមកបង្ហាញ (ឬ None) · spec() → {"rects", "sigma"} ឬ None"""
    changed = pyqtSignal()

    def __init__(self, settings, key, get_video):
        super().__init__()
        self.settings, self.key, self.get_video = settings, key, get_video
        self.rects, self.sigma = [], 20
        try:
            saved = json.loads(settings.value(key, "") or "{}") if settings is not None else {}
            self.rects = [tuple(float(v) for v in r) for r in saved.get("rects", []) if len(r) == 4]
            self.sigma = int(saved.get("sigma", 20))
        except (ValueError, TypeError, AttributeError):
            pass
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("ព្រិលអក្សរដើមលើវីដេអូ (Subtitle / Logo / Watermark) — គូរប្រអប់លើរូប\n"
                        "វីដេអូទាំងអស់ដែលធ្វើ នឹងព្រិលតំបន់ដដែល · ចុចម្តងទៀតដើម្បីកែ ឬលុប")
        self.clicked.connect(self.pick)
        self._label()

    def spec(self):
        return {"rects": list(self.rects), "sigma": self.sigma} if self.rects else None

    def _label(self):
        n = len(self.rects)
        self.setChecked(bool(n))
        self.setText(f"🌫 Blur text ✓ {n} តំបន់" if n else "🌫 Blur text (ព្រិលអក្សរដើម)")

    def pick(self, *_):
        self._label()  # កុំឱ្យការចុចប្តូរស្ថានភាពប៊ូតុងដោយខ្លួនឯង
        video = self.get_video()
        if not video or not os.path.isfile(video):
            return QMessageBox.information(self, "🌫 Blur text", "សូមបញ្ចូលវីដេអូជាមុនសិន — រួចចុច Blur text ដើម្បីគូរប្រអប់លើអក្សរ")
        from studio_page import BlurDialog  # ពេលចុចប៉ុណ្ណោះ (studio_page ធ្ងន់ · ជៀស import វង់)
        total = duration(video)
        start = min(30.0, total * 0.3)
        pix = grab_frame(video, start) or grab_frame(video, 0)
        if pix is None:
            return QMessageBox.warning(self, "🌫 Blur text", "អានរូបពីវីដេអូមិនបាន")
        dlg = BlurDialog(self.window(), pix, self.rects, self.sigma,
                         seek=(total, start, lambda t: grab_frame(video, t)) if total > 1 else None)
        if dlg.exec_() != dlg.Accepted:
            return
        self.rects, self.sigma = list(dlg.canvas.rects), dlg.sigma.value()
        if self.settings is not None:
            self.settings.setValue(self.key, json.dumps({"rects": self.rects, "sigma": self.sigma}))
        self._label()
        self.changed.emit()
