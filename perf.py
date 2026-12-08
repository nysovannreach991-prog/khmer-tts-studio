"""ពិនិត្យ Spec កុំព្យូទ័រ → កម្រិតការកំណត់ដែលណែនាំ (Low / Medium / High)។

កម្រិតរក្សាក្នុង environment (AITEAM1_PERF=low|medium|high · AITEAM1_LOW_SPEC=1 ពេល low)
ដើម្បីឱ្យ process កូន (Whisper …) ដឹងដែរ។

             Low                 Medium               High
UI           គ្មានចលនាតុបតែង       ចលនាពេញ               ចលនាពេញ
Whisper CPU  small · beam 1      turbo · beam 1       turbo · beam 5     (មាន NVIDIA: turbo · beam 5 ជានិច្ច)
libx264      superfast           veryfast             veryfast
Encode ស្រប   1                   2                    3                  (GPU encoder)
"""
import ctypes
import os
import shutil
import subprocess

ENV, ENV_LOW = "AITEAM1_PERF", "AITEAM1_LOW_SPEC"
ENV_FAST = "AITEAM1_FAST"  # ⚡ ធ្វើលឿន — អ្នកប្រើជ្រើសខ្លួនឯង (គ្រប់កម្រិត)
LEVELS = ("low", "medium", "high")
LABELS = {"low": "Low", "medium": "Medium", "high": "High"}
_spec = {}


def _ram_gb():
    try:
        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                       [(n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")]
        m = _Mem()
        m.dwLength = ctypes.sizeof(m)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return m.total / 2 ** 30
    except Exception:  # noqa: BLE001
        pass
    return None


def _cpu_name():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return " ".join(str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).split())
    except Exception:  # noqa: BLE001
        return ""


def _nvidia():
    """(ឈ្មោះកាត, VRAM GB) នៃកាត NVIDIA ធំបំផុត ឬ (None, 0)"""
    smi = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    try:
        out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        best = (None, 0.0)
        for line in out.stdout.splitlines() if out.returncode == 0 else []:
            name, _, mem = line.rpartition(",")
            gb = float(mem) / 1024
            if gb > best[1]:
                best = (name.strip(), gb)
        return best
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None, 0.0


def spec(refresh=False):
    """{"cpu", "threads", "ram" (GB|None), "gpu" (ឈ្មោះ NVIDIA|None), "vram" (GB)} — រកម្តង រួចចងចាំ"""
    if refresh or not _spec:
        gpu, vram = _nvidia()
        _spec.update(cpu=_cpu_name(), threads=os.cpu_count() or 4, ram=_ram_gb(), gpu=gpu, vram=vram)
    return dict(_spec)


def recommend(s=None):
    """កម្រិតដែលសមនឹងកុំព្យូទ័រនេះ"""
    s = s or spec()
    ram = s["ram"] if s["ram"] is not None else 16
    if s["threads"] <= 4 or ram < 8.5:  # កុំព្យូទ័រ "8 GB" រាយការណ៍ ~7.9
        return "low"
    if s["gpu"] and s["vram"] >= 5.5 and s["threads"] >= 8 and ram >= 15.5:
        return "high"
    return "medium"


def describe(s=None):
    s = s or spec()
    ram = f"{s['ram']:.0f} GB" if s["ram"] is not None else "?"
    gpu = f"{s['gpu']} ({s['vram']:.0f} GB)" if s["gpu"] else "គ្មានកាត NVIDIA"
    return f"CPU: {s['cpu'] or '?'} · {s['threads']} thread\nRAM: {ram} · GPU: {gpu}"


def apply(mode="auto"):
    """mode: "auto" (តាម Spec) ឬ low / medium / high → កំណត់ environment · ត្រឡប់កម្រិតដែលប្រើ"""
    level = mode if mode in LEVELS else recommend()
    os.environ[ENV] = level
    os.environ[ENV_LOW] = "1" if level == "low" else "0"
    return level


def level():
    v = os.environ.get(ENV, "")
    return v if v in LEVELS else "high"  # មិនទាន់កំណត់ (script ផ្សេង) → ដូចមុន


def low_spec():
    return level() == "low"


def set_fast(on):
    """⚡ ធ្វើលឿន: Whisper beam 1 (គ្មាន NVIDIA: model small) · Encode preset លឿនបំផុត · រំលង "ចាប់សំឡេងទូរស័ព្ទ" (Demucs)"""
    os.environ[ENV_FAST] = "1" if on else "0"


def fast():
    return os.environ.get(ENV_FAST) == "1"


def default_fast(s=None):
    """🚀 PC ខ្សោយ គ្មានកាត NVIDIA (ឧ. i5 · 8 GB · Intel Iris Xe) → ⚡ ធ្វើលឿន បើកដោយស្វ័យប្រវត្តិ
    (រហូតដល់អ្នកប្រើប្តូរខ្លួនឯង)។ មូលហេតុធំ: Demucs "ចាប់សំឡេងទូរស័ព្ទ" លើ CPU យឺតជាងវីដេអូខ្លួនឯង"""
    s = s or spec()
    return low_spec() and not s.get("gpu")


def ui_first():
    """ឱ្យ UI មានអាទិភាពលើ ffmpeg / Whisper (process កូននៅ Normal) → កម្មវិធីមិនគាំងពេល CPU ពេញ 100%"""
    try:
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00008000)  # ABOVE_NORMAL_PRIORITY_CLASS
    except Exception:  # noqa: BLE001
        pass
