"""📖 មេរៀនសម្រាប់អ្នកចាប់ផ្តើម — overlay លើកម្មវិធីពិត: បំភ្លឺប៊ូតុងដែលត្រូវចុច + ពន្យល់ជាភាសាខ្មែរ (មានសំឡេង)។

លំដាប់: ① Auto Dub (ធ្វើច្រើនរឿងម្តង) → ② ការកំណត់ → ③ Dub Studio (Edge TTS / VoxCPM2) → ④ Logo & Ads
សំឡេងពន្យល់: tutorial/NN.mp3 (បង្កើតជាមុន · គ្មានឯកសារ = បង្ហាញតែអក្សរ) · រូបអ្នកណែនាំ: tutorial/guide.png
"""
import os

from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSettings, Qt, QTimer, QUrl
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import softzoom
import theme

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tutorial")
VERSION = "1"

# (ទំព័រ, គោលដៅ, ចំណងជើង, អត្ថបទ) — អត្ថបទនេះក៏ជាអ្វីដែលសំឡេងអាន (tutorial/01.mp3 …)
STEPS = [
    ("auto", None, "សូមស្វាគមន៍! 👋",
     "សួស្តី! ខ្ញុំនឹងបង្ហាញអ្នកពីរបៀបប្រើកម្មវិធីនេះជាបួនផ្នែកខ្លីៗ។ ទីមួយ ធ្វើវីដេអូច្រើនរឿងដោយស្វ័យប្រវត្តិ។ ទីពីរ ការកំណត់។ "
     "ទីបី កែសម្រួលក្នុង Dub Studio។ និងទីបួន ដាក់ Logo និង Ads។ ចុច បន្ត ដើម្បីចាប់ផ្តើម។"),
    ("auto", "drop", "① Auto Dub — ដាក់រឿងចូល",
     "នេះជាទំព័រ Auto Dub។ អូស Folder រឿងមកទម្លាក់ត្រង់នេះ។ Folder មួយ គឺរឿងមួយ ហើយក្នុង Folder អាចមានវីដេអូច្រើនភាគ។ "
     "បើអ្នកទម្លាក់ច្រើន Folder ក្នុងពេលតែមួយ កម្មវិធីនឹងធ្វើម្តងមួយរឿងៗ រហូតដល់អស់ ដោយអ្នកមិនចាំបាច់ចាំមើលទេ។"),
    ("auto", "go", "① Auto Dub — ចុចចាប់ផ្តើម",
     "បន្ទាប់ពីដាក់រឿងរួច ចុចប៊ូតុង ចាប់ផ្តើម។ កម្មវិធីនឹងស្តាប់សំឡេងដើម បកប្រែជាភាសាខ្មែរ បញ្ចូលសំឡេងខ្មែរ ហើយចេញវីដេអូឲ្យអ្នកដោយស្វ័យប្រវត្តិ។ "
     "វីដេអូដែលធ្វើរួច នៅក្នុងថត Output តាមថ្ងៃ។"),
    ("settings", "voice", "② ការកំណត់ — សំឡេងខ្មែរ",
     "នេះជាផ្ទាំងការកំណត់។ នៅខាងលើ អ្នកអាចជ្រើសសំឡេងខ្មែរ ប្រុស ឬស្រី និងភាសារបស់វីដេអូដើម។"),
    ("settings", "fast", "② ការកំណត់ — ធ្វើលឿន",
     "ត្រង់នេះ ជ្រើសម៉ាស៊ីនស្តាប់សំឡេង។ បើអ្នកចង់ឲ្យរឿងចប់លឿន សូមធីក ធ្វើលឿន។ វានឹងលឿនជាងមុន ប៉ុន្តែគុណភាពថយបន្តិច។"),
    ("settings", "perf", "② ការកំណត់ — កម្រិតកុំព្យូទ័រ",
     "កម្មវិធីពិនិត្យកុំព្យូទ័ររបស់អ្នក ហើយណែនាំកម្រិត Low Medium ឬ High។ ទុកវានៅ Auto គឺល្អបំផុត។ "
     "អ្នកមិនចាំបាច់ដាក់ API Key ទេ កម្មវិធីបកប្រែឲ្យដោយស្វ័យប្រវត្តិតាម License របស់អ្នក។"),
    ("studio", "upload", "③ Dub Studio — បើកវីដេអូ",
     "Dub Studio សម្រាប់ពេលអ្នកចង់កែដោយដៃ។ ចុច Upload a Folder ឬ Video ដើម្បីបើកវីដេអូដែលចង់ធ្វើ។"),
    ("studio", "auto_dub", "③ Dub Studio — បកប្រែ",
     "ចុច Auto Dub ដើម្បីឲ្យកម្មវិធីស្តាប់ បកប្រែ និងចាប់ភេទតួអង្គ ក្នុងមួយចុច។ ឬចុច Transcribe បើអ្នកចង់បានតែអក្សរជាមុនសិន។"),
    ("studio", "table", "③ Dub Studio — កែអត្ថបទ",
     "អក្សរបកប្រែបង្ហាញក្នុងតារាងនេះ។ ចុចពីរដងលើបន្ទាត់ណាមួយ ដើម្បីកែពាក្យ។ អ្នកក៏អាចប្តូរសំឡេងប្រុស ស្រី ឬក្មេង សម្រាប់បន្ទាត់នីមួយៗបានដែរ។"),
    ("studio", "tts", "③ Dub Studio — សំឡេង VoxCPM2",
     "ត្រង់នេះជ្រើសម៉ាស៊ីនបង្កើតសំឡេង។ Edge TTS លឿន និងឥតគិតថ្លៃ។ VoxCPM2 ជាសំឡេង AI ដែលស្តាប់ទៅដូចមនុស្សពិត "
     "ហើយអាចចម្លងសំឡេងតួអង្គដើមបាន ប៉ុន្តែត្រូវការកាត GPU។ រួចចុច Generate Voice។"),
    ("studio", "export", "③ Dub Studio — Export",
     "ពេលស្តាប់ហើយពេញចិត្ត ចុច Export This ដើម្បីដាក់សំឡេងខ្មែរចូលវីដេអូ ហើយរក្សាទុក។"),
    ("logo", "logo_settings", "④ Logo & Ads — ដាក់ Logo",
     "ទំព័រនេះសម្រាប់ដាក់ Logo ឈ្មោះ Page និង Ads លើវីដេអូ។ ចុច ការកំណត់ Logo និង Ads ដើម្បីជ្រើសរូប Logo របស់អ្នក ទីតាំង និងវីដេអូ Ads។"),
    ("logo", "logo_speed", "④ Logo & Ads — Speed · Flip · Scale",
     "ត្រង់នេះ អ្នកអាចបង្កើនល្បឿនវីដេអូ ត្រឡប់ឆ្វេងស្តាំ និងទាញទំហំទទឹង ឬកម្ពស់ ដាច់ពីគ្នាបាន។"),
    ("logo", "logo_go", "④ Logo & Ads — ចាប់ផ្តើម",
     "បន្ថែមវីដេអូចូលក្នុងបញ្ជី រួចចុច ដាក់ Logo។ កម្មវិធីនឹងធ្វើគ្រប់វីដេអូក្នុងបញ្ជីឲ្យអ្នក។"),
    ("auto", None, "រួចរាល់ហើយ! 🎉",
     "អ្នកចេះប្រើហើយ! ចាប់ផ្តើមដោយទម្លាក់ Folder រឿងដំបូងរបស់អ្នក។ បើចង់មើលមេរៀននេះម្តងទៀត សូមចុច មេរៀន នៅក្នុងម៉ឺនុយខាងឆ្វេង។ សូមសំណាងល្អ!"),
]

# 📖 ណែនាំការកំណត់ — ពន្យល់ជម្រើសនីមួយៗក្នុងផ្ទាំង ⚙ ការកំណត់ (សំឡេង: tutorial/sNN.mp3)
SETTINGS_STEPS = [
    ("settings", None, "📖 ណែនាំការកំណត់",
     "នេះជាការណែនាំអំពីការកំណត់ទាំងអស់។ ខ្ញុំនឹងពន្យល់ជម្រើសម្តងមួយៗ ថាវាធ្វើអ្វី និងពេលណាគួរប្រើ។ "
     "ការកំណត់ទាំងអស់ត្រូវបានចងចាំដោយស្វ័យប្រវត្តិ អ្នកមិនចាំបាច់ចុចរក្សាទុកទេ។ ចុច បន្ត ដើម្បីចាប់ផ្តើម។"),
    ("settings", "voice", "🔊 សំឡេងខ្មែរ",
     "ជ្រើសសំឡេងខ្មែរដែលនឹងអានក្នុងវីដេអូ។ មានសំឡេងស្រី និងសំឡេងប្រុស។ បើម៉ាស៊ីនស្តាប់ចាប់ភេទតួអង្គបាន "
     "កម្មវិធីនឹងប្តូរសំឡេងប្រុស ស្រី តាមតួអង្គដោយស្វ័យប្រវត្តិ។"),
    ("settings", "lang", "🎧 ភាសាក្នុងវីដេអូ",
     "ជ្រើសភាសាដែលតួអង្គនិយាយក្នុងវីដេអូដើម ឧទាហរណ៍ ចិន អង់គ្លេស ឬកូរ៉េ។ ជ្រើសឲ្យត្រូវ កម្មវិធីនឹងស្តាប់បានច្បាស់ជាង និងបកប្រែបានត្រឹមត្រូវជាង។"),
    ("settings", "asr", "📝 Model ស្តាប់",
     "នេះជាម៉ាស៊ីនដែលស្តាប់សំឡេងដើម។ ជម្រើសទីមួយ ល្អបំផុត ព្រោះវាចាប់ភេទតួអង្គ និងកែពាក្យខុសឲ្យ។ "
     "បើកុំព្យូទ័រអ្នកគ្មានកាត GPU សូមជ្រើសជម្រើសចុងក្រោយ ដែលមិនប្រើ GPU។"),
    ("settings", "fast", "⚡ ធ្វើលឿន",
     "ធីកត្រង់នេះ បើអ្នកចង់ឲ្យរឿងចប់លឿន។ វីដេអូនឹងចេញលឿនជាងមុន ប៉ុន្តែគុណភាពថយបន្តិច ហើយឯកសារវីដេអូធំជាងមុន។ "
     "បើអ្នកមិនប្រញាប់ទេ សូមកុំធីក។"),
    ("settings", "blur", "🌫 Blur text — ព្រិលអក្សរដើម",
     "ប៊ូតុងនេះសម្រាប់ព្រិលអក្សរដើមលើវីដេអូ ដូចជា Subtitle ចិន ឬ Logo របស់គេ។ ដាក់រឿងចូលជាមុនសិន រួចចុចប៊ូតុងនេះ "
     "ហើយអូសគូរប្រអប់លើអក្សរដែលចង់បិទ។ វីដេអូទាំងអស់នឹងព្រិលត្រង់កន្លែងនោះ។ បើរឿងថ្មីមានអក្សរនៅកន្លែងផ្សេង សូមគូរម្តងទៀត។"),
    ("settings", "merge", "🧩 Merge Part",
     "បើធីក កម្មវិធីនឹងភ្ជាប់ភាគទាំងអស់ក្នុង Folder ជាវីដេអូតែមួយ។ បើមិនធីក ភាគនីមួយៗនឹងចេញជាវីដេអូដាច់ដោយឡែក ដោយប្រើឈ្មោះដូចភាគដើម។"),
    ("settings", "part", "✂ កាត់ជាផ្នែក",
     "បើអ្នកចង់បានវីដេអូខ្លីៗ សូមដាក់ចំនួននាទីត្រង់នេះ ឧទាហរណ៍ សាមសិបនាទី។ កម្មវិធីនឹងកាត់ត្រង់កន្លែងដែលគ្មានអ្នកនិយាយ។ "
     "ទុកនៅ មិនកាត់ បើចង់បានវីដេអូពេញតែមួយ។ ជម្រើសខាងក្រោម រក្សាទុកវីដេអូពេញមួយច្បាប់បន្ថែម ពេលកាត់ជាផ្នែក។"),
    ("settings", "out", "💾 ថត Output",
     "នេះជាកន្លែងដែលវីដេអូធ្វើរួចត្រូវរក្សាទុក។ ចុច ជ្រើស ដើម្បីប្តូរទៅថតផ្សេង ឧទាហរណ៍លើ Drive D បើ Drive C ជិតពេញ។ "
     "វីដេអូត្រូវរៀបតាមថ្ងៃ ក្នុងថតនេះ។"),
    ("settings", "brand", "🏷 ដាក់ Logo និង Ads",
     "ធីកត្រង់នេះ ដើម្បីឲ្យកម្មវិធីដាក់ Logo និង Ads របស់អ្នកលើវីដេអូដោយស្វ័យប្រវត្តិ។ អ្នកត្រូវកំណត់រូប Logo និងវីដេអូ Ads ជាមុនសិន ក្នុងទំព័រ Logo និង Ads។"),
    ("settings", "mute", "🔇 សំឡេងដើម",
     "មានជម្រើសពីរសម្រាប់សំឡេងដើម។ Mute គឺបិទសំឡេងដើមទាំងអស់ នៅសល់តែសំឡេងខ្មែរ។ លុបតែការនិយាយ គឺដកតែសំឡេងតួអង្គនិយាយចេញ "
     "ហើយរក្សាភ្លេង និងសូរផ្សេងៗ ដែលធ្វើឲ្យវីដេអូរស់រវើកជាង ប៉ុន្តែប្រើពេលយូរជាង។"),
    ("settings", "clean", "📞 ចាប់សំឡេងតិចៗ",
     "ធីកត្រង់នេះ បើវីដេអូមានការនិយាយតាមទូរស័ព្ទ ឬសំឡេងតិចៗក្រោមភ្លេង។ កម្មវិធីនឹងបំបែកសំឡេងនិយាយចេញពីភ្លេងជាមុន ដើម្បីកុំឲ្យបាត់ពាក្យ។ វាយឺតជាងបន្តិច។"),
    ("settings", "duck", "🔉 បន្ថយភ្លេងពេលនិយាយ",
     "ជម្រើសនេះធ្វើឲ្យភ្លេងចុះតិចដោយស្វ័យប្រវត្តិ ពេលសំឡេងខ្មែរនិយាយ ហើយឡើងវិញពេលស្ងាត់។ ជ្រើសស្រាល មធ្យម ឬខ្លាំង តាមចិត្ត។ "
     "វាដំណើរការតែពេលអ្នកមិនបាន Mute សំឡេងដើម។"),
    ("settings", "perf", "🖥 កម្រិតកុំព្យូទ័រ",
     "កម្មវិធីពិនិត្យកុំព្យូទ័ររបស់អ្នក ហើយណែនាំកម្រិត Low Medium ឬ High។ ទុកវានៅ Auto គឺល្អបំផុត។ "
     "បើកុំព្យូទ័រដើរយឺត ឬគាំង សូមជ្រើស Low។"),
    ("settings", None, "រួចរាល់! ✅",
     "អ្នកស្គាល់ការកំណត់ទាំងអស់ហើយ។ សម្រាប់អ្នកចាប់ផ្តើម សូមជ្រើសតែសំឡេងខ្មែរ និងភាសាវីដេអូ ហើយទុកអ្វីផ្សេងទៀតដូចដើម។ "
     "បើចង់ស្តាប់ម្តងទៀត ចុចប៊ូតុង ណែនាំ នៅខាងលើផ្ទាំងការកំណត់។"),
]
GUIDES = {"": STEPS, "s": SETTINGS_STEPS}  # បុព្វបទឈ្មោះឯកសារសំឡេង → ជំហាន


def _target(win, key):
    """widget ដែលត្រូវបំភ្លឺ (None = គ្មាន · បង្ហាញប្រអប់កណ្តាល)"""
    sp, st, lp = win.simple_page, win.studio_page, win.logo_page
    return {"drop": lambda: sp.drop, "go": lambda: sp.btn_go, "voice": lambda: sp.voice, "fast": lambda: sp.fast,
            "perf": lambda: sp.perf_level, "lang": lambda: sp.lang, "asr": lambda: sp.asr, "blur": lambda: sp.blur,
            "merge": lambda: sp.merge, "part": lambda: sp.part, "out": lambda: sp.out_dir, "brand": lambda: sp.use_brand,
            "mute": lambda: sp.mute, "clean": lambda: sp.clean_voice, "duck": lambda: sp.duck,
            "upload": lambda: st.btn_upload, "auto_dub": lambda: st.btn_auto,
            "table": lambda: st.table, "tts": lambda: st.tts, "export": lambda: st.btn_export,
            "logo_settings": lambda: lp.btn_settings, "logo_speed": lambda: lp.speed, "logo_go": lambda: lp.btn_go,
            }.get(key, lambda: None)()


def done():
    return QSettings("KhmerTTS", "Studio").value("tutorial_done", "") == VERSION


class Tutorial(QWidget):
    def __init__(self, win, prefix=""):
        super().__init__(win)
        self.win, self.i, self.hole = win, 0, QRectF()
        self.prefix, self.steps = prefix, GUIDES[prefix]  # "" = មេរៀនពេញ · "s" = ណែនាំការកំណត់
        self.settings = QSettings("KhmerTTS", "Studio")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.StrongFocus)
        self.player = QMediaPlayer(self)
        c = theme.C
        self.card = QFrame(self)
        self.card.setObjectName("tutCard")
        self.card.setStyleSheet(
            f"QFrame#tutCard {{ background: {c['card']}; border: 2px solid {c['accent']}; border-radius: 14px; }}"
            f"QLabel {{ background: transparent; border: none; }}"
            f"QLabel#tutTitle {{ font-size: 14pt; font-weight: bold; color: {c['accent']}; }}"
            f"QLabel#tutText {{ font-size: 11pt; }}"
            f"QLabel#tutCount {{ color: {c['muted']}; }}"
            f"QPushButton {{ padding: 7px 16px; border-radius: 8px; font-weight: bold; }}"
            f"QPushButton#tutNext {{ background: {c['accent']}; color: {c['on_accent']}; border: none; }}")
        self.card.setFixedWidth(470)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)
        top = QHBoxLayout()
        self.guide = QLabel()
        pix = QPixmap(os.path.join(DIR, "guide.png"))
        if not pix.isNull():
            self.guide.setPixmap(pix.scaled(softzoom.px(64), softzoom.px(64), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            top.addWidget(self.guide)
        self.title = QLabel()
        self.title.setObjectName("tutTitle")
        self.title.setWordWrap(True)
        top.addWidget(self.title, 1)
        self.btn_sound = QPushButton()
        self.btn_sound.setCheckable(True)
        self.btn_sound.setFixedWidth(46)
        self.btn_sound.setToolTip("បើក / បិទ សំឡេងពន្យល់")
        self.btn_sound.setChecked(self.settings.value("tutorial_sound", "true") in (True, "true"))
        self.btn_sound.toggled.connect(self._sound)
        top.addWidget(self.btn_sound)
        v.addLayout(top)
        self.text = QLabel()
        self.text.setObjectName("tutText")
        self.text.setWordWrap(True)
        v.addWidget(self.text)
        row = QHBoxLayout()
        self.count = QLabel()
        self.count.setObjectName("tutCount")
        row.addWidget(self.count, 1)
        self.btn_skip = QPushButton("រំលង")
        self.btn_skip.clicked.connect(self.finish)
        self.btn_back = QPushButton("◀ ថយ")
        self.btn_back.clicked.connect(lambda: self.go(self.i - 1))
        self.btn_next = QPushButton("បន្ត ▶")
        self.btn_next.setObjectName("tutNext")
        self.btn_next.clicked.connect(lambda: self.go(self.i + 1))
        for b in (self.btn_skip, self.btn_back, self.btn_next):
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        v.addLayout(row)
        win.installEventFilter(self)
        self.setGeometry(win.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self._sound(self.btn_sound.isChecked(), play=False)
        self.go(0)

    # ---------- ជំហាន ----------
    def go(self, i):
        if i >= len(self.steps):
            return self.finish()
        self.i = max(0, i)
        page, key, title, text = self.steps[self.i]
        self.player.stop()
        self._open(page)
        self.title.setText(title)
        self.text.setText(text)
        self.count.setText(f"{self.i + 1} / {len(self.steps)}")
        self.btn_back.setEnabled(self.i > 0)
        self.btn_next.setText("✅ ចប់" if self.i == len(self.steps) - 1 else "បន្ត ▶")
        self.btn_skip.setVisible(self.i < len(self.steps) - 1)
        tw = self.card.width() - softzoom.px(36)  # QLabel wordWrap: កម្ពស់ត្រូវគណនាតាមទទឹង (បើមិនដូច្នេះ អក្សរត្រូវកាត់)
        self.text.setFixedWidth(softzoom.raw(tw))
        for lab in (self.text, self.title):  # ដកដែនកំណត់ចាស់ចេញមុនគណនា (បើមិនដូច្នេះ កម្ពស់កើនរាល់ជំហាន)
            lab.setMinimumHeight(0)
            lab.setMaximumHeight(16777215)
        self.text.setFixedHeight(softzoom.raw(self.text.heightForWidth(tw) + 12))
        head_w = tw - softzoom.px(56) - (softzoom.px(74) if self.guide.pixmap() else 0)
        self.title.setFixedHeight(softzoom.raw(max(self.title.heightForWidth(head_w) + 2,
                                                   softzoom.px(64) if self.guide.pixmap() else 0)))
        self.card.setFixedHeight(softzoom.raw(self.card.layout().totalHeightForWidth(self.card.width())))
        self.hole = QRectF()
        self._place()
        QTimer.singleShot(480, lambda n=self.i: n == self.i and self._place())  # ទំព័រ/ផ្ទាំង រំកិលចប់ → រកទីតាំងពិត
        QTimer.singleShot(520, lambda n=self.i: n == self.i and self._play())
        QTimer.singleShot(950, lambda n=self.i: n == self.i and self._place())

    def _open(self, page):
        """បើកទំព័ររបស់ជំហាន (settings = ទំព័រ Auto + ផ្ទាំងការកំណត់)"""
        win, sp = self.win, self.win.simple_page
        want_side = page == "settings"
        if not want_side and sp.btn_settings.isChecked():
            sp.btn_settings.setChecked(False)
        if not (want_side and sp.btn_settings.isChecked() and win.stack.currentWidget() is sp):
            win._nav_go(page)  # ផ្ទាំងការកំណត់បើករួច → កុំបើកម្តងទៀត (វារំកិលត្រឡប់ទៅលើ)
        self.raise_()

    def _place(self):
        key = self.steps[self.i][1]
        w = _target(self.win, key) if key else None
        if w is not None and self.steps[self.i][0] == "settings":
            self.win.simple_page.side_scroll.ensureWidgetVisible(w, 0, 120)
        if w is not None and w.isVisible() and not w.visibleRegion().isEmpty():
            r = QRect(w.mapTo(self.win, QPoint(0, 0)), w.size()).adjusted(-8, -8, 8, 8) & self.rect()
            self.hole = QRectF(r)
        else:
            self.hole = QRectF()
        cw, ch, m = self.card.width(), self.card.height(), 18
        if self.hole.isEmpty():
            x, y = (self.width() - cw) / 2, (self.height() - ch) / 2
        else:
            h = self.hole
            spots = [(h.center().x() - cw / 2, h.bottom() + m), (h.center().x() - cw / 2, h.top() - ch - m),
                     (h.left() - cw - m, h.center().y() - ch / 2), (h.right() + m, h.center().y() - ch / 2)]
            fits = [(x, y) for x, y in spots if -40 <= x <= self.width() - cw + 40 and 0 <= y <= self.height() - ch]
            x, y = fits[0] if fits else ((self.width() - cw) / 2, self.height() - ch - m)
        self.card.move(int(min(max(x, m), self.width() - cw - m)), int(min(max(y, m), self.height() - ch - m)))
        self.card.raise_()
        self.update()

    # ---------- សំឡេង ----------
    def _sound(self, on, play=True):
        self.btn_sound.setText("🔊" if on else "🔇")
        self.settings.setValue("tutorial_sound", on)
        if not on:
            self.player.stop()
        elif play:
            self._play()

    def _play(self):
        path = os.path.join(DIR, f"{self.prefix}{self.i + 1:02d}.mp3")
        if self.btn_sound.isChecked() and os.path.isfile(path):
            self.player.setMedia(QMediaContent(QUrl.fromLocalFile(path)))
            self.player.setVolume(100)
            self.player.play()

    # ---------- គូរ / event ----------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        if not self.hole.isEmpty():
            cut = QPainterPath()
            cut.addRoundedRect(self.hole, 10, 10)
            path = path.subtracted(cut)
        p.fillPath(path, QColor(0, 0, 0, 185))
        if not self.hole.isEmpty():
            p.setPen(QPen(QColor(theme.C["accent"]), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(self.hole, 10, 10)

    def eventFilter(self, obj, e):
        if obj is self.win and e.type() == QEvent.Resize:
            self.setGeometry(self.win.rect())
            QTimer.singleShot(0, self._place)
        return False

    def mousePressEvent(self, e):  # ចុចក្រៅប្រអប់ = មិនធ្វើអ្វី (កុំឱ្យចុចធ្លាយទៅកម្មវិធី)
        e.accept()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.go(self.i + 1)
        elif e.key() == Qt.Key_Left:
            self.go(self.i - 1)
        elif e.key() == Qt.Key_Escape:
            self.finish()

    def finish(self):
        self.player.stop()
        self.win.removeEventFilter(self)
        if self.prefix:  # ណែនាំការកំណត់ → ទុកផ្ទាំងការកំណត់បើក ឱ្យអ្នកប្រើកំណត់បន្ត
            return self.close()
        self.settings.setValue("tutorial_done", VERSION)
        sp = self.win.simple_page
        if sp.btn_settings.isChecked():
            sp.btn_settings.setChecked(False)
        self.win._nav_go("auto")
        self.close()


def start(win, prefix=""):
    old = getattr(win, "_tutorial", None)
    try:
        if old is not None:
            old.close()
    except RuntimeError:  # ត្រូវបានលុបរួច
        pass
    win._tutorial = Tutorial(win, prefix)
    return win._tutorial
