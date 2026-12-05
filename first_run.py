"""🚀 ដំឡើងលើកដំបូង — window តែមួយ: ពិនិត្យឯកសារដែលត្រូវការ → ដំឡើងអ្វីដែលខ្វះ → Health check។
ប្រើកម្មវិធីបានតែពេលគ្មានចំណុច ❌ (⚠ = ប្រើបាន តែគួរដឹង)។

ប្រើ Step របស់ setup_check (ដំឡើង) និងការពិនិត្យរបស់ health_check (សាកពិត) — មិនសរសេរឡើងវិញទេ។
"""
import threading

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget

import health_check
import setup_check
import theme
import whisper_srt

VERSION = "1"  # ប្តូរលេខ → អ្នកប្រើទាំងអស់ឃើញ window នេះម្តងទៀត
ICONS = {"wait": "○", "run": "⏳", "ok": "✅", "warn": "⚠️", "fail": "❌"}


def inventory(asr, novocal):
    """[(key, ចំណងជើង, ទំហំ, Step|None)] — គ្រប់អ្វីដែលកម្មវិធីត្រូវការ · Step = ខ្វះ ត្រូវដំឡើង (ហៅក្នុង thread)"""
    missing = {s.key: s for s in setup_check.plan(asr, novocal)}
    rows = [("vc", "🧩 Microsoft VC++ Runtime", "~25 MB"), ("ffmpeg", "🎬 ffmpeg (សំឡេង និងវីដេអូ)", "~115 MB")]
    if asr in ("whisper", "gemini"):
        rows.append(("whisper", "🎙 ម៉ាស៊ីនស្តាប់ Whisper", "~100 MB"))
        if whisper_srt.has_nvidia():
            rows.append(("gpu", "⚡ GPU NVIDIA (CUDA)", "~1.5 GB"))
        rows.append(("model", "🧠 Model ស្តាប់ (Whisper turbo)", "~1.6 GB"))
    elif asr != "gemini_only":
        rows.append(("sensevoice", "🎙 ម៉ាស៊ីនស្តាប់ SenseVoice", "~300 MB"))
    if novocal:
        rows.append(("demucs", "🎤 លុបការនិយាយ (Demucs)", "~100 MB+"))
    known = {k for k, _, _ in rows}
    rows += [(s.key, s.title, s.size) for s in missing.values() if s.key not in known]
    return [(k, title, size, missing.get(k)) for k, title, size in rows]


class FirstRunDialog(QDialog):
    """exec_() → Accepted = រួចរាល់ អាចប្រើបាន · Rejected = បិទកម្មវិធី"""

    def __init__(self, parent, asr, novocal, make_checks, owner=False, on_progress=None):
        super().__init__(parent)
        self.asr, self.novocal, self.make_checks, self.on_progress = asr, novocal, make_checks, on_progress
        self.setWindowTitle("🚀 ដំឡើងលើកដំបូង")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setMinimumSize(760, 600)
        self.resize(860, 700)
        self.setModal(True)
        self.items, self.checks, self.res = [], [], []   # ដំឡើង: [key, title, size, step, state, detail, frac]
        self.stage, self.passed = "scan", False
        c = theme.C
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        head = QLabel("🚀 រៀបចំ Mr.Reach Dubber Ultimate សម្រាប់ប្រើលើកដំបូង")
        head.setStyleSheet("font-size: 15pt; font-weight: bold;")
        lay.addWidget(head)
        self.sub = QLabel("")
        self.sub.setWordWrap(True)
        self.sub.setStyleSheet(f"color: {c['muted']};")
        lay.addWidget(self.sub)
        self.steps_lab = QLabel("")
        self.steps_lab.setTextFormat(Qt.RichText)
        lay.addWidget(self.steps_lab)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.rows_lay = QVBoxLayout(body)
        self.rows_lay.setContentsMargins(0, 0, 6, 0)
        self.rows_lay.setSpacing(6)
        self.rows_lay.addStretch()
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        self.total = QProgressBar()
        self.total.setRange(0, 1000)
        self.total.setTextVisible(False)
        self.total.setFixedHeight(10)
        lay.addWidget(self.total)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_skip = QPushButton("រំលង (Admin)")
        self.btn_skip.setToolTip("សម្រាប់ Admin ប៉ុណ្ណោះ — ចូលកម្មវិធីដោយមិនរង់ចាំ")
        self.btn_skip.setVisible(owner)
        self.btn_skip.clicked.connect(self.accept)
        self.btn_retry = QPushButton("🔁 សាកម្តងទៀត")
        self.btn_retry.clicked.connect(self.start)
        self.btn_quit = QPushButton("បិទកម្មវិធី")
        self.btn_quit.clicked.connect(self.reject)
        self.btn_go = QPushButton("✅ ចាប់ផ្តើមប្រើ")
        self.btn_go.setDefault(True)
        self.btn_go.clicked.connect(self.accept)
        for b in (self.btn_skip, self.btn_retry, self.btn_quit, self.btn_go):
            foot.addWidget(b)
        lay.addLayout(foot)
        self.install_rows, self.check_rows = [], []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.start()

    # ---------- ការងារ (thread) ----------
    def start(self):
        self.stage, self.passed, self.error = "scan", False, ""
        self.items, self.checks, self.res = [], [], []
        self._built = None
        self.btn_retry.setEnabled(False)
        self.btn_go.setEnabled(False)
        self.timer.start(200)
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            self.items = [[k, t, s, step, "run" if step else "ok", "" if step else "✓ មានរួចហើយ", 0.0]
                          for k, t, s, step in inventory(self.asr, self.novocal)]
            for it in self.items:
                if it[3]:
                    it[4] = "wait"
            self.stage = "install"
            for it in self.items:
                step = it[3]
                if not step:
                    continue
                it[4] = "run"

                def report(frac, text, it=it):
                    it[6], it[5] = frac, text
                try:
                    step.run(report)
                    it[4], it[5], it[6] = "ok", "✓ ដំឡើងរួច", 1.0
                except Exception as e:  # noqa: BLE001
                    it[4], it[5] = "fail", health_check._human(str(e))
            self.stage = "health"
            self.checks = self.make_checks()
            self.res = [("run", "កំពុងសាក...")] * len(self.checks)
            threads = [threading.Thread(target=self._one, args=(i, fn), daemon=True) for i, (_, fn) in enumerate(self.checks)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        except Exception as e:  # noqa: BLE001
            self.error = health_check._human(str(e))
        self.stage = "done"

    def _one(self, i, fn):
        try:
            self.res[i] = ("ok", fn())
        except health_check.Warn as w:
            self.res[i] = ("warn", str(w))
        except Exception as e:  # noqa: BLE001
            self.res[i] = ("fail", health_check._human(str(e)))

    # ---------- UI ----------
    def _row(self, title, size=""):
        c = theme.C
        box = QFrame()
        box.setObjectName("frRow")
        box.setStyleSheet(f"QFrame#frRow {{ background: {c['card']}; border: 1px solid {c['border']}; border-radius: 6px; }}")
        bl = QHBoxLayout(box)
        bl.setContentsMargins(12, 7, 12, 7)
        icon = QLabel("○")
        icon.setFixedWidth(26)
        name = QLabel(f"{title}  <span style='color:{c['faint']}'>{size}</span>" if size else title)
        name.setTextFormat(Qt.RichText)
        name.setMinimumWidth(250)
        detail = QLabel("")
        detail.setWordWrap(True)
        bl.addWidget(icon)
        bl.addWidget(name)
        bl.addWidget(detail, 1)
        self.rows_lay.insertWidget(self.rows_lay.count() - 1, box)
        return box, icon, detail

    def _section(self, text):
        lab = QLabel(text)
        lab.setStyleSheet("font-weight: bold; margin-top: 6px;")
        self.rows_lay.insertWidget(self.rows_lay.count() - 1, lab)
        return lab

    def _build_rows(self):
        key = (len(self.items), len(self.checks))
        if key == self._built:
            return
        if self._built is None or key[0] != self._built[0]:  # បញ្ជីថ្មី (ចាប់ផ្តើម / សាកម្តងទៀត)
            while self.rows_lay.count() > 1:
                w = self.rows_lay.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.install_rows, self.check_rows = [], []
            if self.items:
                self._section("① ឯកសារដែលកម្មវិធីត្រូវការ")
                self.install_rows = [self._row(it[1], it[2]) for it in self.items]
        if self.checks and not self.check_rows:
            self._section("② Health check — សាកថាប្រើបានពិត")
            self.check_rows = [self._row(name) for name, _ in self.checks]
        self._built = key

    def _refresh(self):
        c = theme.C
        colors = {"ok": c["success"], "warn": c["warn"], "fail": c["error"], "run": c["muted"], "wait": c["faint"]}
        self._build_rows()
        for it, (_, icon, detail) in zip(self.items, self.install_rows):
            icon.setText(ICONS[it[4]])
            detail.setText(it[5][:90])
            detail.setStyleSheet(f"color: {colors[it[4]]};")
        for (state, text), (_, icon, detail) in zip(self.res, self.check_rows):
            icon.setText(ICONS[state])
            detail.setText(text)
            detail.setStyleSheet(f"color: {colors[state]};")
        todo = [it for it in self.items if it[3]]
        done = sum(1.0 if it[4] in ("ok", "fail") else max(it[6], 0.0) for it in todo)
        checked = sum(s != "run" for s, _ in self.res)
        frac = {"scan": 0.03, "install": 0.05 + 0.75 * (done / len(todo) if todo else 1.0),
                "health": 0.8 + 0.2 * (checked / len(self.res) if self.res else 0.0), "done": 1.0}[self.stage]
        self.total.setValue(int(1000 * frac))
        if self.on_progress:
            self.on_progress(None if self.stage == "done" else frac)
        mark = lambda s: f"<b style='color:{c['accent']}'>{s}</b>"  # noqa: E731
        names = [("scan", "① ពិនិត្យឯកសារ"), ("install", "② ដំឡើង"), ("health", "③ Health check"), ("done", "④ រួចរាល់")]
        self.steps_lab.setText("  ›  ".join(mark(t) if k == self.stage else t for k, t in names))
        cur = next((it for it in self.items if it[4] == "run"), None)
        self.sub.setText({"scan": "កំពុងពិនិត្យថាកុំព្យូទ័រនេះមានអ្វីខ្លះហើយ...",
                          "install": f"កំពុងដំឡើង: {cur[1]} — សូមកុំបិទកម្មវិធី (ត្រូវការអ៊ីនធឺណិត)" if cur else "កំពុងដំឡើង...",
                          "health": "កំពុងសាកអ៊ីនធឺណិត · ffmpeg · ស្តាប់សំឡេង · សំឡេងខ្មែរ · បកប្រែ ...",
                          "done": ""}[self.stage])
        if self.stage != "done":
            self.note.setText("")
            return
        self.timer.stop()
        bad = [it[1] for it in self.items if it[4] == "fail"] + [n for (n, _), (s, _) in zip(self.checks, self.res) if s == "fail"]
        warn = sum(s == "warn" for s, _ in self.res)
        self.passed = not bad and not self.error
        self.btn_retry.setEnabled(True)
        self.btn_go.setEnabled(self.passed)
        if self.passed:
            self.note.setText("✅ រួចរាល់ទាំងអស់ — អាចប្រើកម្មវិធីបានហើយ!" + (f"  (⚠ {warn} ចំណុចគួរដឹង — នៅតែប្រើបាន)" if warn else ""))
            self.note.setStyleSheet(f"color: {c['success']}; font-weight: bold;")
        else:
            self.note.setText(f"❌ មិនទាន់ប្រើបាន — {self.error or ' · '.join(bad)[:120]}\nពិនិត្យអ៊ីនធឺណិត រួចចុច 🔁 សាកម្តងទៀត")
            self.note.setStyleSheet(f"color: {c['error']}; font-weight: bold;")

    def reject(self):  # ✕ / Esc = បិទកម្មវិធី (មិនអាចរំលង)
        self.timer.stop()
        if self.on_progress:
            self.on_progress(None)
        super().reject()

    def accept(self):
        self.timer.stop()
        if self.on_progress:
            self.on_progress(None)
        super().accept()

