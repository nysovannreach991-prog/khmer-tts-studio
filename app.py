"""កម្មវិធីបម្លែងអត្ថបទទៅជាសំឡេង (TTS) — edge-tts និង Gemini TTS"""
import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import net_tls  # noqa: F401  (HTTPS ប្រើ CA របស់ certifi ជាមុន)
import uuid
import wave

import aiohttp
import aiohttp.abc
import edge_tts
from flask import Flask, jsonify, render_template, request, send_from_directory

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # Python ឯកជន (embeddable) មិនបន្ថែមថតកម្មវិធីខ្លួនឯង

import srt_dub
import transcribe
import video_dub
import video_merge
import gemini_direct

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_LOCAL = os.environ.get("LOCALAPPDATA", "")
# ដំឡើងដោយ Setup (.exe) → កម្មវិធីនៅក្នុង AppData (មើលមិនឃើញ) → លទ្ធផលទៅ Videos\AI Team 1 ដែលងាយរក
INSTALLED = bool(_LOCAL) and os.path.normcase(BASE_DIR).startswith(os.path.normcase(os.path.join(_LOCAL, "AITeam1")))
if INSTALLED:
    _home = os.path.expanduser("~")
    _videos = next((d for d in (os.path.join(_home, "Videos"), os.path.join(_home, "OneDrive", "Videos"),
                                os.path.join(_home, "Documents")) if os.path.isdir(d)), _home)
    OUTPUT_DIR = os.path.join(_videos, "AI Team 1")
else:
    OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_MODELS = [
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-2.5-pro-preview-tts",
    "gemini-2.5-flash-preview-tts",
]
_GEMINI_FEMALE = [
    "Kore", "Zephyr", "Leda", "Aoede", "Callirrhoe", "Autonoe", "Despina", "Erinome",
    "Laomedeia", "Achernar", "Gacrux", "Pulcherrima", "Vindemiatrix", "Sulafat",
]
_GEMINI_MALE = [
    "Puck", "Charon", "Fenrir", "Orus", "Enceladus", "Iapetus", "Umbriel", "Algieba",
    "Algenib", "Rasalgethi", "Alnilam", "Schedar", "Achird", "Zubenelgenubi", "Sadachbia", "Sadaltager",
]
GEMINI_VOICES = [{"name": v, "gender": "Female"} for v in _GEMINI_FEMALE] + \
                [{"name": v, "gender": "Male"} for v in _GEMINI_MALE]
GEMINI_CHUNK_CHARS = 3000

EDGE_CHUNK_CHARS = 800      # ទំហំផ្នែកនីមួយៗសម្រាប់បង្កើតស្របគ្នា
EDGE_CONCURRENCY = 16       # ចំនួនការភ្ជាប់ទៅ Edge ក្នុងពេលតែមួយ
EDGE_RETRIES = 5          # រង់ចាំ 1+2+4+8 វិនាទី ពេលបណ្តាញដាច់មួយភ្លែត
EDGE_TIMEOUT = 60         # វិនាទីអតិបរមាក្នុងការព្យាយាមម្តង (ផ្នែក 800 តួអក្សរ ប្រើ ~10s)
EDGE_CACHE_DIR = (os.path.join(_LOCAL, "AITeam1", "cache", "edge") if INSTALLED
                  else os.path.join(OUTPUT_DIR, ".cache", "edge"))
os.makedirs(EDGE_CACHE_DIR, exist_ok=True)

app = Flask(__name__)
_edge_voices_cache = None


def _out_name(engine, ext):
    return f"{engine}_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.{ext}"


# ---------------- Edge TTS ----------------

def _signed(value, unit):
    value = int(value)
    return f"{'+' if value >= 0 else ''}{value}{unit}"


class _CachingResolver(aiohttp.abc.AbstractResolver):
    """ចងចាំ DNS — ការភ្ជាប់ស្របគ្នាច្រើនមិនចាំបាច់រក DNS ម្តងទៀតទេ ហើយប្រើលទ្ធផលចាស់ពេល DNS ខូច។"""
    TTL = 600
    _cache = {}
    _lock = threading.Lock()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        key = (host, port, family)
        with self._lock:
            hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        try:
            addrs = await aiohttp.ThreadedResolver().resolve(host, port, family)
        except OSError:
            if hit:
                return hit[1]
            raise
        with self._lock:
            self._cache[key] = (time.time(), addrs)
        return addrs

    async def close(self):
        pass


_dns_resolver = _CachingResolver()


def _edge_cache_path(text, voice, rate, pitch, volume):
    key = hashlib.sha1(f"{voice}|{rate}|{pitch}|{volume}|{text}".encode("utf-8")).hexdigest()
    return os.path.join(EDGE_CACHE_DIR, key + ".mp3")


def _is_no_audio(e):
    """Edge មិនបានផ្ញើសំឡេង (NoAudioReceived និង subclass របស់វា ក្នុង edge-tts គ្រប់កំណែ)"""
    return (any(c.__name__ == "NoAudioReceived" for c in type(e).__mro__)
            or "No audio" in str(e) or "without sending any audio" in str(e)
            or "before sending any audio" in str(e))


async def edge_audio_async(text, voice, rate=0, pitch=0, volume=0):
    """ត្រឡប់ MP3 bytes — ប្រើ cache ប្រសិនបើធ្លាប់បង្កើតរួច ហើយព្យាយាមម្តងទៀតពេលបណ្តាញខូច។"""
    cache = _edge_cache_path(text, voice, rate, pitch, volume)
    if os.path.exists(cache):
        with open(cache, "rb") as f:
            return f.read()

    async def fetch():
        communicate = edge_tts.Communicate(
            text, voice,
            rate=_signed(rate, "%"), pitch=_signed(pitch, "Hz"), volume=_signed(volume, "%"),
            connector=aiohttp.TCPConnector(resolver=_dns_resolver),
        )
        data = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                data.extend(chunk.get("data", b""))
        return data

    audio = bytearray()
    for attempt in range(EDGE_RETRIES):
        try:
            # websocket របស់ Edge គ្មាន timeout ពេលទទួល — Microsoft ឈប់ផ្ញើពាក់កណ្តាលទី → ជាប់រហូត
            try:
                audio = await asyncio.wait_for(fetch(), EDGE_TIMEOUT)
            except asyncio.TimeoutError:
                raise RuntimeError(f"អស់ពេល {EDGE_TIMEOUT}s") from None
            if not audio:
                raise RuntimeError("Edge TTS មិនបានផ្ញើសំឡេងមកវិញ")
            break
        except Exception as e:
            # edge-tts 7.4+ ប្តូរសារ "No audio was received" ទៅជាប្រយោគវែងផ្សេង → ធ្វើឱ្យដូចគ្នា
            # ដើម្បីឱ្យកន្លែងព្យាយាមម្តងទៀត / បន្ថយល្បឿន / រំលងបន្ទាត់ (srt_dub) នៅស្គាល់
            msg = "No audio was received" if _is_no_audio(e) else str(e)
            # "No audio" = អត្ថបទអានមិនបាន (មិនមែនបណ្តាញ) — ព្យាយាមតែម្តងទៀតគត់
            if attempt == EDGE_RETRIES - 1 or (attempt >= 1 and "No audio" in msg):
                raise RuntimeError(f"Edge TTS: {msg}") from None
            await asyncio.sleep(2 ** attempt)

    tmp = f"{cache}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "wb") as f:
        f.write(audio)
    try:
        os.replace(tmp, cache)
    except OSError:  # បន្ទាត់ដូចគ្នា (ឧ. "好的") បង្កើតស្របគ្នា → Windows ចាក់សោ cache — មួយទៀតបានរក្សាទុករួចហើយ
        try:
            os.remove(tmp)
        except OSError:
            pass
    return bytes(audio)


EDGE_MIN_VERSION = (7, 3, 1)  # Microsoft បដិសេធ (403) កំណែចាស់ជាងនេះ


def edge_outdated():
    try:
        v = tuple(int(x) for x in edge_tts.__version__.split(".")[:3])
    except (AttributeError, ValueError):
        return False
    return v < EDGE_MIN_VERSION


def reload_edge_tts():
    """ផ្ទុក edge_tts ឡើងវិញបន្ទាប់ពី pip upgrade — មិនបាច់បើកកម្មវិធីឡើងវិញ"""
    global edge_tts, _edge_voices_cache
    import importlib
    import sys
    for name in [m for m in sys.modules if m == "edge_tts" or m.startswith("edge_tts.")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    edge_tts = importlib.import_module("edge_tts")
    _edge_voices_cache = None
    return edge_tts.__version__


def edge_audio(text, voice, rate=0, pitch=0, volume=0):
    return asyncio.run(edge_audio_async(text, voice, rate, pitch, volume))


async def _edge_parallel(chunks, voice, rate, pitch, volume):
    sem = asyncio.Semaphore(EDGE_CONCURRENCY)

    async def one(chunk):
        async with sem:
            return await edge_audio_async(chunk, voice, rate, pitch, volume)

    return await asyncio.gather(*(one(c) for c in chunks))


def edge_tts_generate(text, voice, rate=0, pitch=0, volume=0):
    # បំបែកអត្ថបទវែងជាផ្នែកតូចៗ ហើយបង្កើតស្របគ្នា — MP3 frames អាចភ្ជាប់គ្នាដោយផ្ទាល់
    chunks = split_text(text, EDGE_CHUNK_CHARS)
    parts = asyncio.run(_edge_parallel(chunks, voice, rate, pitch, volume))
    name = _out_name("edge", "mp3")
    with open(os.path.join(OUTPUT_DIR, name), "wb") as f:
        for part in parts:
            f.write(part)
    return name


def get_edge_voices():
    global _edge_voices_cache
    if _edge_voices_cache is None:
        voices = asyncio.run(edge_tts.list_voices())
        voices.sort(key=lambda v: (not v["Locale"].startswith("km-"), v["Locale"], v["ShortName"]))
        _edge_voices_cache = [
            {"name": v["ShortName"], "locale": v["Locale"], "gender": v["Gender"]} for v in voices
        ]
    return _edge_voices_cache


# ---------------- Gemini TTS ----------------

def split_text(text, limit=GEMINI_CHUNK_CHARS):
    """បំបែកអត្ថបទវែងជាផ្នែកៗ តាមកថាខណ្ឌ/ប្រយោគ ដើម្បីកុំឱ្យលើសដែនកំណត់។"""
    chunks, current = [], ""
    for para in re.split(r"\n\s*\n", text.strip()):
        pieces = [para] if len(para) <= limit else re.split(r"(?<=[។៕!?.])\s*", para)
        for piece in pieces:
            while len(piece) > limit:
                chunks.append(piece[:limit])
                piece = piece[limit:]
            if len(current) + len(piece) + 2 > limit and current:
                chunks.append(current)
                current = ""
            current = f"{current}\n\n{piece}" if current else piece
    if current.strip():
        chunks.append(current)
    return [c for c in chunks if c.strip()]


BAYON_URL = "https://bayongateway.com/v1/chat/completions"
# Server OpenAI-compatible ផ្ទាល់ខ្លួន (ឧ. Gemini Router របស់ម្ចាស់តាម Tailscale) — GUI កំណត់ពី QSettings
# មាន → key ដែលមិនមែន Google (AIza…) ទៅទីនេះជំនួស Bayon
OPENAI_BASE_URL = ""
# ⚡ Gemini Router ក្នុងកម្មវិធី (Direct) — engine របស់ Router ក្នុង process នេះ (gemini_direct.py) · GUI កំណត់ពី QSettings
# បើក → _custom_url() = DIRECT_URL (ឈ្នះ Base URL) · key ដែលមិនមែន Google (AIza…) → engine · គ្មាន key → DIRECT_KEY
ROUTER_ENABLED = False  # False = ដកការភ្ជាប់ Gemini Router ចេញពីកម្មវិធី (UI លាក់ · engine មិនបើក)
ROUTER_DIRECT = False
ROUTER_DIR = ""
DIRECT_URL = "direct://gemini-router"  # "url" សញ្ញា → _gateway_post ហៅ gemini_direct ជំនួស HTTP
DIRECT_KEY = "sk-gemini-router-direct-key"  # key និម្មិត (ទម្រង់ sk-…) ពេលអ្នកប្រើគ្មាន key — ឱ្យកូដ "ត្រូវការ key" ឆ្លងកាត់


def _load_relay_url():
    """Relay របស់ម្ចាស់ (Cloudflare Worker) — មិនមែនការសម្ងាត់ទេ (key នៅលើ Relay) · ដាក់ក្នុង update_config.json"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_config.json"),
                  encoding="utf-8") as f:
            return json.load(f).get("relay_url", "").strip().rstrip("/")
    except (OSError, ValueError):
        return ""


# អតិថិជនគ្មាន key ផ្ទាល់ខ្លួន → GUI ប្រើ License (AT1-…) ជា "key" → បកប្រែតាម Relay (key របស់ម្ចាស់)
RELAY_URL = _load_relay_url()


def _relay_post(license_key, model, body):
    import licensing
    req = urllib.request.Request(
        f"{RELAY_URL}/v1/generate", data=json.dumps({"model": model, "body": body}).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "X-License": license_key, "X-Machine": licensing.machine_code(),
                 # Cloudflare បិទ "Python-urllib" (error 1010 — ស្គាល់ថាជា bot) → ប្រើឈ្មោះកម្មវិធីជំនួស
                 "User-Agent": "AITeam1 (Windows)"})
    try:
        with urllib.request.urlopen(req, timeout=max(_timeout(body), 180)) as resp:  # Relay សាក key ច្រើន → យូរជាង
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except Exception:
            pass
        raise RuntimeError(f"ម៉ាស៊ីនបកប្រែ (Relay) error {e.code}: {str(detail)[:300]}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"ម៉ាស៊ីនបកប្រែ (Relay) ភ្ជាប់មិនបាន ({e.reason}) — ពិនិត្យអ៊ីនធឺណិត") from None


def _custom_url():
    if ROUTER_DIRECT:  # Router ក្នុងកម្មវិធី — ឈ្នះ Base URL
        return DIRECT_URL
    base = OPENAI_BASE_URL.strip().rstrip("/")
    if not base:
        return ""
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def router_progress(job_id, title, done, total, status="running", model=""):
    """រាយការណ៍វឌ្ឍនភាពបកប្រែទៅ Dashboard របស់ Server ផ្ទាល់ខ្លួន (Gemini Router: POST /v1/progress →
    បង្ហាញក្នុង Live Traffic Orbit) · ផ្ញើនៅខាងក្រោយ ហើយមិនអើពើកំហុស — មិនត្រូវរំខាន/ពន្យារការបកប្រែឡើយ
    (Server ដែលគ្មាន endpoint នេះ → 404 ស្ងាត់ៗ) · មិនផ្ញើ key ទេ"""
    url = _custom_url()
    if not url or url == DIRECT_URL:  # ក្នុងកម្មវិធី → គ្មាន Dashboard
        return
    url = url[: -len("/chat/completions")] + "/progress"
    payload = json.dumps({"job_id": job_id, "title": str(title)[:200], "done": done, "total": total,
                          "unit": "lines", "status": status, "model": model or ""}).encode("utf-8")

    def send():
        try:
            req = urllib.request.Request(url, data=payload, method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3).close()
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=send, daemon=True).start()


transcribe.progress_hook = router_progress


def custom_models(api_key=""):
    """Model ទាំងអស់ដែល Server ផ្ទាល់ខ្លួនមាន (GET /v1/models — OpenAI-compatible, ឧ. Gemini Router)
    → [(id, ឈ្មោះបង្ហាញ), ...] · គ្មាន server / endpoint → []"""
    url = _custom_url()
    if not url:
        return []
    if url == DIRECT_URL:
        return gemini_direct.models()
    url = url[: -len("/chat/completions")] + "/models"
    headers = {"Accept": "application/json"}
    key = clean_key(api_key)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError(f"ទាញបញ្ជី model ពី {url} មិនបាន ({getattr(e, 'reason', e)})") from None
    out = []
    for m in data.get("data", []) if isinstance(data, dict) else data:
        mid = str(m.get("id", "")).strip() if isinstance(m, dict) else str(m).strip()
        if mid:
            out.append((mid, str(m.get("name") or mid) if isinstance(m, dict) else mid))
    return out
# model ដែល Bayon មិនមាន → model ជិតបំផុតដែលមាន
BAYON_MODELS = {"gemini-3.5-flash": "gemini-3.8-flash", "gemini-3.1-pro-preview": "gemini-3.7-pro",
                "gemini-2.5-flash": "gemini-3-flash"}


def clean_key(key):
    """API key ពីប្រអប់ — លុបស្លាក "API Key:" / សញ្ញាសម្រង់ / ដកឃ្លា ដែលច្រើនតែជាប់មកពេល copy"""
    key = (key or "").strip().strip('"\'')
    if ":" in key and not key.lower().startswith("http"):
        key = key.rsplit(":", 1)[1].strip().strip('"\'')
    return key.split()[0] if key.split() else ""


# sk-… = key server ផ្ទាល់ខ្លួន (ឧ. sk-team-… របស់ Share Gate) — កុំឱ្យបាត់ពេលដាក់ជាមួយ key Bayon/Google
_KEY_RE = re.compile(r"bayon_sk_[A-Za-z0-9_\-]+|AIza[0-9A-Za-z_\-]{30,}|\bsk-[A-Za-z0-9_\-]{16,}")


def parse_keys(text):
    """key ច្រើន (បំបែកដោយ , / ដកឃ្លា / បន្ទាត់ថ្មី ឬ paste ទាំងស្លាក "API Key:") → list ដោយមិនស្ទួន"""
    found = _KEY_RE.findall(text or "")
    if not found:  # key ទម្រង់ផ្សេង → មួយក្នុងមួយផ្នែក
        found = [clean_key(p) for p in re.split(r"[,;\n]+", text or "")]
    return list(dict.fromkeys(k for k in found if k))


def join_keys(text):
    return ",".join(parse_keys(text))


def is_gateway_key(key):
    """True = key ទាំងអស់ជា Bayon / server ផ្ទាល់ខ្លួន (មិនអាចប្រើ Gemini TTS)"""
    keys = parse_keys(key)
    return bool(keys) and all(k.startswith("bayon_sk_") or k.upper().startswith("AT1-") or is_openai_key(k)
                              or (_custom_url() and not k.startswith("AIza")) for k in keys)


# key ដែលមានបញ្ហា → រំលងរហូតដល់ពេលនេះ (time.time()) · key_switch_hook(msg) ប្រាប់ GUI ពេលប្តូរ key
_bad_keys = {}
_key_lock = threading.Lock()
key_switch_hook = None
_KEY_DEAD = ("401", "402", "403", "quota", "Quota", "insufficient", "expired", "invalid", "Invalid", "balance",
             "API_KEY_INVALID", "PERMISSION_DENIED")


def key_label(key):
    return f"{key[:10]}…{key[-4:]}" if len(key) > 16 else key


def key_status(text):
    """[(key, បញ្ហា ឬ None)] សម្រាប់បង្ហាញក្នុង UI"""
    now = time.time()
    with _key_lock:
        return [(k, _bad_keys[k][1] if k in _bad_keys and _bad_keys[k][0] > now else None) for k in parse_keys(text)]


def _key_problem(msg):
    """None = កំហុសធម្មតា (បណ្តាញ/500) · វិនាទីដែលត្រូវរំលង key នេះ"""
    code = re.search(r"API error (\d+)", msg)
    code = int(code.group(1)) if code else 0
    if code == 429 and not any(w in msg for w in ("quota", "Quota", "insufficient", "balance")):
        return 60  # ហៅញឹកពេក → សម្រាកបន្តិច
    if code in (401, 402, 403, 429) or (code == 400 and any(w in msg for w in _KEY_DEAD)):
        return 6 * 3600
    return None


def _schema_lower(schema):
    """Gemini schema ("ARRAY", "OBJECT"...) → JSON schema ("array", "object"...)"""
    if isinstance(schema, dict):
        return {k: (v.lower() if k == "type" and isinstance(v, str) else _schema_lower(v)) for k, v in schema.items()}
    if isinstance(schema, list):
        return [_schema_lower(x) for x in schema]
    return schema


def _json_text(text):
    """ចម្លើយ JSON ដែលអាចរុំក្នុង ```json ... ``` → JSON សុទ្ធ"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    starts = [i for i in (text.find("["), text.find("{")) if i >= 0]
    return text[min(starts):] if starts else text


def _timeout(body):
    """អត្ថបទ (បកប្រែ) ឆ្លើយក្នុង ~10–30វិ — 120វិ គ្មានចម្លើយ = ជាប់ → ព្យាយាមម្តងទៀត (កុំរង់ចាំ 5 នាទី)
    សំឡេង (ស្តាប់ / TTS) ត្រូវការយូរជាង"""
    config = body.get("generationConfig", {})
    has_audio = any("inlineData" in p for c in body.get("contents", []) for p in c.get("parts", []))
    return 300 if has_audio or "AUDIO" in config.get("responseModalities", []) else 120


# ---------------- OpenAI (ChatGPT) API — key sk-… ដោយគ្មាន Server ផ្ទាល់ខ្លួន ----------------
OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_DEFAULT_MODEL = "gpt-6-luna"  # ថោក និងលឿន — គ្រប់គ្រាន់សម្រាប់បកប្រែ subtitle
# (id, ឈ្មោះ, $ ក្នុង 1M token ចូល, $ ក្នុង 1M token ចេញ) — តម្លៃ Standard ពី developers.openai.com/api/docs/pricing
# (ខែវិច្ឆិកា 2026) · វាស់លើរឿងពិត: 1000 បន្ទាត់ ≈ 13k token ចូល + 18k ចេញ (រឿង 2000 បន្ទាត់ ≈ 26k + 36k)
OPENAI_MODELS = [
    ("gpt-6-luna", "GPT-6 Luna (ថោកបំផុត · លឿន)", 0.10, 0.50),
    ("gpt-5.6-luna", "GPT-5.6 Luna", 0.20, 1.20),
    ("gpt-5.4-nano", "GPT-5.4 nano", 0.20, 1.25),
    ("gpt-5-nano", "GPT-5 nano", 0.05, 0.40),
    ("gpt-5-mini", "GPT-5 mini", 0.25, 2.00),
    ("gpt-5.4-mini", "GPT-5.4 mini", 0.75, 4.50),
    ("gpt-6.1-terra", "GPT-6.1 Terra", 1.00, 5.00),
    ("gpt-5.6-terra", "GPT-5.6 Terra", 2.00, 12.00),
    ("gpt-6.1-sol", "GPT-6.1 Sol", 2.00, 10.00),
    ("gpt-6-sol", "GPT-6 Sol", 2.00, 10.00),
    ("gpt-5.6-sol", "GPT-5.6 Sol", 4.00, 20.00),
    ("gpt-5.4", "GPT-5.4", 2.50, 15.00),
    ("gpt-5.2", "GPT-5.2", 1.75, 14.00),
    ("gpt-5.1", "GPT-5.1", 1.25, 10.00),
    ("gpt-5", "GPT-5", 1.25, 10.00),
    ("gpt-5.5", "GPT-5.5", 5.00, 30.00),
    ("gpt-6-astra", "GPT-6 Astra (ខ្លាំងបំផុត · ថ្លៃ)", 10.00, 50.00),
    ("gpt-4.1-mini", "GPT-4.1 mini", 0.40, 1.60),
    ("gpt-4.1", "GPT-4.1", 2.00, 8.00),
    ("gpt-4o-mini", "GPT-4o mini", 0.15, 0.60),
    ("gpt-4o", "GPT-4o", 2.50, 10.00),
    ("o3", "o3 (គិតយូរ)", 2.00, 8.00),
]
OPENAI_TRACKING_ID = ""  # GUI កំណត់ — ផ្ញើជា user + metadata.tracking_id ឱ្យឃើញ/ចែកក្នុង Usage dashboard របស់ OpenAI
usage = {"requests": 0, "input": 0, "output": 0, "cost": 0.0}  # token OpenAI ដែលប្រើក្នុងវគ្គនេះ (GUI បង្ហាញ)
_usage_lock = threading.Lock()


def is_openai_key(key):
    """sk-… ដោយគ្មាន Server ផ្ទាល់ខ្លួន = key OpenAI (ChatGPT) · មាន Server → key Router (ឧ. sk-team-…)"""
    return key.startswith("sk-") and not _custom_url()


def openai_price(model):
    """($ ក្នុង 1M token ចូល, ចេញ) ឬ None បើមិនស្គាល់ model"""
    for mid, _, inp, out in OPENAI_MODELS:
        if mid == model:
            return inp, out
    return None


def openai_model_label(model):
    for mid, name, inp, out in OPENAI_MODELS:
        if mid == model:
            return f"{name} · ${inp:.2f} / ${out:.2f} ក្នុង 1M token (ចូល / ចេញ)"
    return model


def _track_usage(model, data):
    u = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(u, dict):
        return
    inp, out = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    price = openai_price(model) or (0.0, 0.0)
    with _usage_lock:
        usage["requests"] += 1
        usage["input"] += inp
        usage["output"] += out
        usage["cost"] += (inp * price[0] + out * price[1]) / 1e6


def usage_text():
    """ឧ. "12 សំណើ · 45,210 token ≈ $0.03" ឬ "" បើមិនទាន់ប្រើ"""
    with _usage_lock:
        if not usage["requests"]:
            return ""
        return (f"{usage['requests']} សំណើ · {usage['input'] + usage['output']:,} token "
                f"(ចូល {usage['input']:,} · ចេញ {usage['output']:,}) ≈ ${usage['cost']:.3f}")


def _gateway_post(api_key, model, body, url=None):
    """Bayon Gateway ឬ server OpenAI-compatible ផ្ទាល់ខ្លួន (url) ឬ OpenAI (url = OPENAI_API_URL) —
    បម្លែង body ទម្រង់ Gemini ទៅ/មក ដើម្បីឱ្យកូដផ្សេងមិនបាច់ដឹង"""
    openai = url == OPENAI_API_URL
    name = ("OpenAI" if openai else "Gemini Router (ក្នុងកម្មវិធី)" if url == DIRECT_URL
            else "Server ផ្ទាល់ខ្លួន" if url else "Bayon")
    config = body.get("generationConfig", {})
    if "AUDIO" in config.get("responseModalities", []):
        raise RuntimeError(f"Gemini TTS មិនអាចប្រើតាម {name} បានទេ — សូមប្រើ Edge TTS (ឥតគិតថ្លៃ) "
                           "ឬ Gemini API Key ពី Google (AIza...)")
    content = []
    for part in body["contents"][0]["parts"]:
        if "inlineData" in part:
            mime = part["inlineData"]["mimeType"]
            fmt = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav"}.get(mime, "mp3")
            content.append({"type": "input_audio", "input_audio": {"data": part["inlineData"]["data"], "format": fmt}})
        elif "text" in part:
            content.append({"type": "text", "text": part["text"]})
    want_json = config.get("responseMimeType") == "application/json"
    if want_json:
        schema = json.dumps(_schema_lower(config.get("responseSchema", {})), ensure_ascii=False)
        content.append({"type": "text", "text": f"Reply with ONLY valid JSON (no markdown) matching this JSON schema: {schema}"})
    if openai and model.startswith("gemini"):  # ទំព័រដែលនៅប្រើឈ្មោះ model Gemini → model OpenAI ដើម
        model = OPENAI_DEFAULT_MODEL
    payload = {"model": model if url else BAYON_MODELS.get(model, model),
               "messages": [{"role": "user", "content": content}]}
    if not openai or model.startswith(("gpt-5", "gpt-6", "o")):  # GPT-4.x មិនទទួល reasoning_effort
        payload["reasoning_effort"] = "low"  # low = លឿនជាងច្រើនដង គុណភាពដដែល
    if openai:
        if want_json:
            payload["response_format"] = {"type": "json_object"}
        if OPENAI_TRACKING_ID:  # ឃើញក្នុង Usage dashboard (user) · ចែកតាមអតិថិជន/រឿង
            # (metadata មិនបាន — OpenAI ទាមទារ store=true ដែលរក្សាទុកសន្ទនានៅ OpenAI → 400)
            payload["user"] = OPENAI_TRACKING_ID[:64]
    if url == DIRECT_URL:  # engine របស់ Router ក្នុង process នេះ (gemini_direct) — គ្មាន HTTP
        try:
            data = gemini_direct.chat_completion(payload, timeout=max(_timeout(body), 600), router_dir=ROUTER_DIR)
        except RuntimeError:
            raise
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"{name}: {str(e)[:300]}") from None
    else:
        req = urllib.request.Request(url or BAYON_URL, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {clean_key(api_key)}"})
        try:
            # server ផ្ទាល់ខ្លួន (Router តាម Chrome) យឺត ហើយរង់ចាំជាជួរពេលមិត្តភក្តិច្រើនប្រើ → រង់ចាំយូរជាង
            # (Router ខ្លួនឯងកំណត់ 300វិ ក្នុងមួយសំណើ — បើយើងឈប់មុនវា សំណើនៅតែរត់ក្នុង Chrome ហើយរវល់កាន់តែខ្លាំង)
            slow = url and not openai  # OpenAI ឆ្លើយលឿន (10–30វិ) → timeout ធម្មតា
            with urllib.request.urlopen(req, timeout=max(_timeout(body), 600) if slow else _timeout(body)) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail)["error"]["message"]
            except Exception:
                pass
            if openai and e.code == 401:
                detail = (f"key OpenAI {key_label(clean_key(api_key))} មិនត្រូវ — ពិនិត្យនៅ platform.openai.com/api-keys "
                          f"(key Router sk-team-… ត្រូវដាក់ Base URL Server ផ្ទាល់ខ្លួនផង)")
            elif openai and (e.code == 429 and "quota" in str(detail).lower() or e.code == 402):
                detail = (f"key OpenAI {key_label(clean_key(api_key))} អស់ credit — បញ្ចូលលុយនៅ platform.openai.com/billing "
                          f"({str(detail)[:120]})")
            elif url and e.code == 401:
                detail = (f"key {key_label(clean_key(api_key))} មិនត្រូវ — សូមប្រើ key ដែលម្ចាស់ Server ផ្តល់ឱ្យ "
                          f"(ឧ. sk-team-… ពី share_gate.json) មិនមែន key Bayon/Router ទេ")
            elif not url and (e.code == 402 or "credit" in str(detail).lower()):
                detail = (f"key {key_label(clean_key(api_key))} អស់ credit — បញ្ចូលលុយនៅ bayongateway.com "
                          f"ឬប្តូរ key ក្នុង ⚙ ការកំណត់ ({str(detail)[:120]})")
            raise RuntimeError(f"{name} API error {e.code}: {str(detail)[:300]}") from None
        except urllib.error.URLError as e:
            if not url:
                raise
            raise RuntimeError(f"{name}: ភ្ជាប់ {url} មិនបាន ({e.reason}) — កុំព្យូទ័រម្ចាស់បើក? Tailscale ភ្ជាប់?") from None
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"{name} ឆ្លើយតបមិនត្រឹមត្រូវ: {json.dumps(data)[:300]}") from None
    if openai:
        _track_usage(payload["model"], data)
    return {"candidates": [{"content": {"parts": [{"text": _json_text(text) if want_json else text}]}}]}


def gemini_post(api_key, model, body):
    """ហៅ Gemini generateContent ហើយត្រឡប់ JSON response (Bayon key → Bayon Gateway ដោយស្វ័យប្រវត្តិ)
    api_key អាចមាន key ច្រើន — key មានបញ្ហា (អស់ quota / ផុតកំណត់ / ខុស) → ប្តូរទៅ key បន្ទាប់ដោយស្វ័យប្រវត្តិ"""
    keys = parse_keys(api_key)
    if "AUDIO" in body.get("generationConfig", {}).get("responseModalities", []):
        keys = [k for k in keys if not k.startswith("bayon_sk_")] or keys  # Gemini TTS: តែ key Google
    if len(keys) <= 1:
        return _post_one(keys[0] if keys else "", model, body)
    now = time.time()
    with _key_lock:
        order = [k for k in keys if _bad_keys.get(k, (0,))[0] <= now] or keys
    last = None
    for n, key in enumerate(order):
        try:
            return _post_one(key, model, body)
        except RuntimeError as e:
            skip = _key_problem(str(e))
            if skip is None:
                raise
            last = e
            with _key_lock:
                _bad_keys[key] = (time.time() + skip, str(e)[:120])
            if n + 1 < len(order) and key_switch_hook:
                key_switch_hook(f"🔑 Key {key_label(key)} មានបញ្ហា ({str(e)[:80]}) → ប្តូរទៅ {key_label(order[n + 1])}")
    raise RuntimeError(f"Key ទាំង {len(order)} មានបញ្ហា — {last}")


_relay_caps = None


def relay_hears_audio():
    """Relay មាន key Google/Bayon (ស្តាប់សំឡេងបាន) ឬទេ — សួរ /health ម្តង · Relay ចាស់ (គ្មានលេខ) → True ដូចមុន"""
    global _relay_caps
    if _relay_caps is None:
        try:
            req = urllib.request.Request(f"{RELAY_URL}/health", headers={"User-Agent": "AITeam1 (Windows)"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                _relay_caps = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return True  # សាកម្តងទៀតលើកក្រោយ
    if "openai" not in _relay_caps:
        return True
    return (_relay_caps.get("google", 0) + _relay_caps.get("bayon", 0)) > 0


def hears_audio(api_key):
    """True = key ទាំងអស់ទៅកាន់ server ដែលស្តាប់សំឡេងបាន (Google / Bayon / Relay)។
    Server ផ្ទាល់ខ្លួន (Gemini Router តាម Chrome) ទទួលសំឡេងតែមិនបាន upload ទៅ Gemini (សាក: "NO AUDIO")"""
    for k in parse_keys(api_key) or [clean_key(api_key)]:
        if _custom_url() and not k.startswith("AIza") and not k.startswith("bayon_sk_") \
                and not (k.upper().startswith("AT1-") and RELAY_URL):
            return False
        if k.upper().startswith("AT1-") and RELAY_URL and not relay_hears_audio():
            return False  # Relay មានតែ key OpenAI → Whisper + បកប្រែអត្ថបទ
        if is_openai_key(k):  # model chat OpenAI មិនទទួលសំឡេង (input_audio) → Whisper + បកប្រែអត្ថបទ
            return False
    return True


def _post_one(api_key, model, body):
    api_key = clean_key(api_key)
    if api_key.upper().startswith("AT1-") and RELAY_URL:  # License → Relay របស់ម្ចាស់
        return _relay_post(api_key, model, body)
    if api_key.startswith("bayon_sk_"):
        return _gateway_post(api_key, model, body)
    if _custom_url() and not api_key.startswith("AIza"):  # key server ផ្ទាល់ខ្លួន (ឧ. sk-…)
        return _gateway_post(api_key, model, body, url=_custom_url())
    if api_key.startswith("sk-"):  # OpenAI (ChatGPT) API
        return _gateway_post(api_key, model, body, url=OPENAI_API_URL)
    req = urllib.request.Request(
        GEMINI_URL.format(model=model),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_timeout(body)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except Exception:
            pass
        raise RuntimeError(f"Gemini API error {e.code}: {detail}") from None
    return data


def _gemini_call(api_key, model, voice, text, style):
    prompt = f"{style.strip()}:\n{text}" if style.strip() else text
    data = gemini_post(api_key, model, {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    })
    try:
        part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    except (KeyError, IndexError):
        raise RuntimeError(f"Gemini មិនបានផ្ញើសំឡេងមកវិញ: {json.dumps(data)[:500]}") from None
    rate_match = re.search(r"rate=(\d+)", part.get("mimeType", ""))
    return base64.b64decode(part["data"]), int(rate_match.group(1)) if rate_match else 24000


def gemini_tts_generate(text, api_key, model, voice, style=""):
    if not api_key:
        raise RuntimeError("សូមបញ្ចូល Gemini API Key (ឬកំណត់ GEMINI_API_KEY)")
    pcm, sample_rate = io.BytesIO(), 24000
    for chunk in split_text(text):
        audio, sample_rate = _gemini_call(api_key, model, voice, chunk, style)
        pcm.write(audio)

    name = _out_name("gemini", "wav")
    with wave.open(os.path.join(OUTPUT_DIR, name), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.getvalue())
    return name


# ---------------- Text cleanup ----------------

_PAREN_RE = re.compile(r"\([^()]*\)|（[^（）]*）")


def strip_parens(text):
    """លុបអត្ថបទក្នុងវង់ក្រចក (ឈ្មោះតួអង្គ) — ឧ. "(សុខា): សួស្តី" → "សួស្តី" """
    prev = None
    while prev != text:  # វង់ក្រចកជាន់គ្នា
        prev, text = text, _PAREN_RE.sub(" ", text)
    lines = [re.sub(r"^[\s:：៖\-–—]+", "", line) for line in text.split("\n")]
    return "\n".join(re.sub(r"[ \t]{2,}", " ", line).strip() for line in lines).strip()


# ---------------- Routes ----------------

@app.route("/")
def index():
    return render_template(
        "index.html",
        gemini_voices=GEMINI_VOICES,
        gemini_models=GEMINI_MODELS,
        stt_models=transcribe.MODELS,
        has_env_key=bool(os.environ.get("GEMINI_API_KEY")),
    )


@app.route("/api/edge-voices")
def edge_voices():
    try:
        return jsonify(get_edge_voices())
    except Exception as e:
        return jsonify({"error": f"មិនអាចទាញយកបញ្ជីសំឡេង: {e}"}), 500


@app.route("/api/tts", methods=["POST"])
def tts():
    p = request.get_json(force=True)
    text = (p.get("text") or "").strip()
    if p.get("strip_parens", True):
        text = strip_parens(text)
    if not text:
        return jsonify({"error": "សូមបញ្ចូលអត្ថបទ"}), 400
    try:
        if p.get("engine") == "gemini":
            name = gemini_tts_generate(
                text,
                api_key=(p.get("api_key") or "").strip() or os.environ.get("GEMINI_API_KEY", ""),
                model=p.get("model") or GEMINI_MODELS[0],
                voice=p.get("voice") or "Kore",
                style=p.get("style") or "",
            )
        else:
            name = edge_tts_generate(
                text,
                voice=p.get("voice") or "km-KH-SreymomNeural",
                rate=p.get("rate", 0), pitch=p.get("pitch", 0), volume=p.get("volume", 0),
            )
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify({"file": name, "url": f"/outputs/{name}"})


@app.route("/api/srt/parse", methods=["POST"])
def srt_parse():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "សូមជ្រើសរើសឯកសារ .srt"}), 400
    cues = srt_dub.parse_srt(f.read().decode("utf-8-sig", "replace"))
    if not cues:
        return jsonify({"error": "មិនមាន subtitle ក្នុងឯកសារនេះទេ"}), 400
    return jsonify({"cues": cues})


_TMP_PREFIXES = ("simple_", "novocal_", "vdub_", "brand_", "merge_", "auto_merge_", "vsrt_", "studio_", "gemvoice_",
                 "stt_", "tts_update_", "ffmpeg_dl_", "vcredist_", "khmer_tts_preview_", "dubber_stage_")


def clean_temp(max_age_h=6):
    """លុប Folder បណ្តោះអាសន្នរបស់កម្មវិធីដែលនៅសល់ពីលើកមុន (កម្មវិធីបិទ / គាំងពាក់កណ្តាលការងារ → មិនបានលុប)។
    រឿងមួយអាចបន្សល់ទុក 5–25 GB → ដ្រាយ C: ពេញ → ការងារក្រោយៗបរាជ័យ។
    លុបតែរបស់ដែលគ្មានឯកសារណាប្តូរក្នុង max_age_h ម៉ោងចុងក្រោយ (មិនប៉ះការងារដែលកំពុងរត់)។ ត្រឡប់ចំនួន byte ដែលលុប"""
    import shutil
    root, limit, freed = tempfile.gettempdir(), time.time() - max_age_h * 3600, 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if not name.startswith(_TMP_PREFIXES):
            continue
        path = os.path.join(root, name)
        try:
            if os.path.isfile(path):
                files = [path]
            else:
                files = [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs]
            if os.path.getmtime(path) > limit or any(os.path.getmtime(f) > limit for f in files):
                continue
            size = sum(os.path.getsize(f) for f in files)
            if os.path.isfile(path):
                os.remove(path)
            else:
                shutil.rmtree(path, ignore_errors=True)
            if not os.path.exists(path):
                freed += size
        except OSError:
            continue
    return freed


def safe_name(name, limit=0):
    """ឈ្មោះឯកសារសុវត្ថិភាព — រក្សាអក្សរខ្មែរ (រួមទាំងស្រៈ) ហើយប្តូរតែតួអក្សរដែល Windows មិនអនុញ្ញាត

    limit > 0 → កាត់ឈ្មោះវែងឱ្យនៅត្រឹម limit តួ: រក្សាក្បាល + កន្ទុយ (លេខភាគ EP01… នៅខាងចុង)។
    """
    s = re.sub(r'[\\/:*?"<>|\s.]+', "_", name).strip("_")
    if limit and len(s) > limit:
        tail = min(12, limit // 3)
        head = s[:limit - tail - 1].rstrip("_្")  # កុំបញ្ចប់ត្រង់ជើងអក្សរ (coeng) ដាច់
        s = f"{head}_{s[-tail:].lstrip('_')}"
    return s


def name_limit(out_dir, levels=2):
    """ប្រវែងឈ្មោះរឿងអតិបរមា ដើម្បីឱ្យផ្លូវឯកសារពេញ (Folder + ឯកសារ ដែលឈ្មោះដដែលលេចច្រើនដង)
    មិនលើស 260 តួរបស់ Windows — បើលើស ffmpeg ថា "cannot find the path specified\""""
    return max(12, min(60, (238 - len(os.path.abspath(out_dir)) - levels * 32) // levels))


class BadRequest(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _dub_setup(p):
    """អានការកំណត់ពី request ហើយត្រឡប់ arguments សម្រាប់ srt_dub.start_job"""
    cues = p.get("cues") or []
    if p.get("strip_parens", True):
        cues = [dict(c, text=strip_parens(c["text"])) for c in cues]
        cues = [c for c in cues if c["text"]]
    if not cues:
        raise BadRequest("មិនមាន subtitle")
    if not shutil.which("ffmpeg"):
        raise BadRequest("រកមិនឃើញ ffmpeg — សូមដំឡើង ffmpeg ហើយដាក់ក្នុង PATH", 500)

    engine = "gemini" if p.get("engine") == "gemini" else "edge"
    if engine == "gemini":
        opts = {
            "api_key": (p.get("api_key") or "").strip() or os.environ.get("GEMINI_API_KEY", ""),
            "model": p.get("model") or GEMINI_MODELS[0],
            "voice": p.get("voice") or "Kore",
            "style": p.get("style") or "",
        }
        if not opts["api_key"]:
            raise BadRequest("សូមបញ្ចូល Gemini API Key (ឬកំណត់ GEMINI_API_KEY)")
        if is_gateway_key(opts["api_key"]):
            raise BadRequest("Bayon key ប្រើបានសម្រាប់ស្តាប់ និងបកប្រែ ប៉ុន្តែមិនអាចបង្កើតសំឡេង Gemini TTS ទេ — "
                             "សូមប្តូរ Engine ទៅ Edge TTS (ឥតគិតថ្លៃ) ខាងស្តាំ")
    else:
        opts = {
            "voice": p.get("voice") or "km-KH-SreymomNeural",
            "rate": p.get("rate", 0), "pitch": p.get("pitch", 0), "volume": p.get("volume", 0),
        }

    if p.get("auto_gender"):
        # ជ្រើសសំឡេងតាមភេទរបស់បន្ទាត់នីមួយៗ (បន្ទាត់មិនស្គាល់ភេទ ប្រើសំឡេងចម្បង)
        by_gender = {"female": p.get("voice_female"), "male": p.get("voice_male")}
        cues = [dict(c, voice=by_gender.get(c.get("gender") or "") or None) for c in cues]

    return dict(
        cues=cues, engine=engine, opts=opts, out_dir=OUTPUT_DIR,
        fmt="mp3" if p.get("format") == "mp3" else "wav",
        fit=bool(p.get("fit", True)),
        max_speed=min(max(float(p.get("max_speed", 1.5)), 1.0), 3.0),
        # Edge ទ្រាំបាន 32–48 ស្របគ្នា (រង់ចាំបណ្តាញ) · Gemini មានកម្រិត rate limit → មិនលើស 16
        workers=min(max(int(p.get("workers", 32)), 1), 16 if engine == "gemini" else 64),
        edge_audio=edge_audio, gemini_call=_gemini_call,
    )


@app.route("/api/srt", methods=["POST"])
def srt_start():
    try:
        args = _dub_setup(request.get_json(force=True))
    except BadRequest as e:
        return jsonify({"error": str(e)}), e.code
    return jsonify({"job": srt_dub.start_job(**args)})


@app.route("/api/video-dub", methods=["POST"])
def video_dub_start():
    """SRT + វីដេអូ → សំឡេង TTS → ដាក់ចូលវីដេអូ → កាត់ជាផ្នែកៗ"""
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "សូមជ្រើសរើសវីដេអូ"}), 400
    try:
        p = json.loads(request.form.get("payload") or "{}")
        args = _dub_setup(p)
    except (BadRequest, json.JSONDecodeError) as e:
        return jsonify({"error": str(e)}), getattr(e, "code", 400)

    base, ext = os.path.splitext(os.path.basename(f.filename))
    fd, video = tempfile.mkstemp(suffix=ext or ".mp4")
    os.close(fd)
    f.save(video)
    try:
        video_dub.probe(video)
    except Exception as e:
        os.remove(video)
        return jsonify({"error": f"មិនអាចអានវីដេអូនេះបានទេ: {e}"}), 400

    safe = safe_name(base) or "video"
    name_base = f"{safe}_dub_{time.strftime('%Y%m%d_%H%M%S')}"
    orig_volume = min(max(float(p.get("orig_volume", 0.15)), 0.0), 1.0)
    part_sec = max(float(p.get("part_minutes", 10)), 0) * 60

    def post(job, pcm):
        job["folder"], job["parts"] = video_dub.mix_and_split(
            video, pcm, args["cues"], OUTPUT_DIR, name_base, orig_volume, part_sec, job)

    def cleanup():
        try:
            os.remove(video)
        except OSError:
            pass

    return jsonify({"job": srt_dub.start_job(**args, post=post, on_finish=cleanup)})


@app.route("/api/transcribe", methods=["POST"])
def transcribe_start():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "សូមជ្រើសរើសឯកសារសំឡេង"}), 400
    api_key = (request.form.get("api_key") or "").strip() or os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        return jsonify({"error": "សូមបញ្ចូល Gemini API Key (ឬកំណត់ GEMINI_API_KEY)"}), 400
    if not shutil.which("ffmpeg"):
        return jsonify({"error": "រកមិនឃើញ ffmpeg — សូមដំឡើង ffmpeg ហើយដាក់ក្នុង PATH"}), 500

    base, ext = os.path.splitext(os.path.basename(f.filename))
    fd, src = tempfile.mkstemp(suffix=ext or ".bin")
    os.close(fd)
    f.save(src)
    base = safe_name(base) or "audio"
    model = request.form.get("model") or transcribe.MODELS[0]
    job_id = transcribe.start_job(
        src, api_key, model,
        with_gender=request.form.get("gender", "1") == "1",
        target=request.form.get("target", "") if request.form.get("target") in transcribe.LANGUAGES else "",
        out_dir=OUTPUT_DIR, base_name=base, gemini_post=gemini_post,
    )
    return jsonify({"job": job_id})


def _merge_base_name(filename):
    base = os.path.splitext(os.path.basename(filename))[0]
    base = re.sub(r"[_\-\s]*(part|ភាគ|ep)?[_\-\s]*\d+$", "", base, flags=re.I)  # លុប "_part01" ពីចុង
    if not base:  # ឈ្មោះគ្រាន់តែ "part01" → ប្រើឈ្មោះថត (ឧ. "រឿង_dub_..._parts")
        base = re.sub(r"_parts$", "", os.path.basename(os.path.dirname(filename)))
    return safe_name(base) or "video"


def _video_inputs(min_count):
    """វីដេអូពី upload (form "videos") ឬពីឯកសារក្នុង outputs/ (JSON {paths}).
    ត្រឡប់ (paths, names, temp_files, options)"""
    if not shutil.which("ffmpeg"):
        raise BadRequest("រកមិនឃើញ ffmpeg — សូមដំឡើង ffmpeg ហើយដាក់ក្នុង PATH", 500)
    temp_files = []
    if request.files:
        uploads = request.files.getlist("videos")
        for f in uploads:
            fd, path = tempfile.mkstemp(suffix=os.path.splitext(f.filename)[1] or ".mp4")
            os.close(fd)
            f.save(path)
            temp_files.append(path)
        paths, names, opts = temp_files, [f.filename for f in uploads], request.form
    else:
        opts = request.get_json(force=True)
        root = os.path.realpath(OUTPUT_DIR)
        paths = [os.path.realpath(os.path.join(OUTPUT_DIR, x)) for x in opts.get("paths") or []]
        if any(os.path.commonpath([root, x]) != root or not os.path.isfile(x) for x in paths):
            raise BadRequest("រកមិនឃើញឯកសារ")
        names = paths
    if len(paths) < min_count:
        for f in temp_files:
            os.remove(f)
        raise BadRequest("សូមជ្រើសរើសវីដេអូយ៉ាងតិច 2" if min_count > 1 else "សូមជ្រើសរើសវីដេអូ")
    return paths, names, temp_files, opts


@app.route("/api/merge", methods=["POST"])
def merge_start():
    """បញ្ចូលវីដេអូច្រើនទៅជាមួយ — ពីឯកសារដែល upload ឬពីឯកសារក្នុង outputs/ (JSON {paths})"""
    try:
        paths, names, temp_files, opts = _video_inputs(2)
    except BadRequest as e:
        return jsonify({"error": str(e)}), e.code
    force = str(opts.get("reencode")).lower() in ("1", "true")
    job_id = video_merge.start_job(paths, OUTPUT_DIR, _merge_base_name(names[0]), force, temp_files)
    return jsonify({"job": job_id})


@app.route("/api/mute", methods=["POST"])
def mute_start():
    """លុបសំឡេងចេញពីវីដេអូ (មួយ ឬច្រើន) — ចម្លងវីដេអូផ្ទាល់ មិន encode ឡើងវិញ"""
    try:
        paths, names, temp_files, _ = _video_inputs(1)
    except BadRequest as e:
        return jsonify({"error": str(e)}), e.code
    bases = [safe_name(os.path.splitext(os.path.basename(n))[0]) or "video" for n in names]
    return jsonify({"job": video_merge.start_mute_job(paths, bases, OUTPUT_DIR, temp_files)})


_MEDIA_KIND = {".mp4": "video", ".mkv": "video", ".mp3": "audio", ".wav": "audio", ".srt": "srt"}


@app.route("/api/history")
def history():
    """ឯកសារទាំងអស់ក្នុង outputs/ (ថ្មីបំផុតមុន) — ដើម្បីកុំឱ្យលទ្ធផលបាត់ពេល reload"""
    items = []
    for entry in os.scandir(OUTPUT_DIR):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():  # ថតវីដេអូដែលបានកាត់ជាផ្នែកៗ
            files = [f for f in os.scandir(entry.path) if f.is_file() and f.name.endswith(".mp4")]
            if not files:
                continue
            items.append({
                "kind": "parts", "name": entry.name, "mtime": max(f.stat().st_mtime for f in files),
                "parts": [{"name": f.name, "path": f"{entry.name}/{f.name}", "size": f.stat().st_size}
                          for f in sorted(files, key=lambda f: f.name)],
            })
        elif os.path.splitext(entry.name)[1].lower() in _MEDIA_KIND:
            st = entry.stat()
            items.append({"kind": _MEDIA_KIND[os.path.splitext(entry.name)[1].lower()], "name": entry.name,
                          "path": entry.name, "size": st.st_size, "mtime": st.st_mtime})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return jsonify(items[:int(request.args.get("limit", 100))])


@app.route("/api/jobs/<job_id>")
def job_status(job_id):
    job = srt_dub.jobs.get(job_id)
    if not job:
        return jsonify({"error": "រកមិនឃើញការងារ"}), 404
    data = dict(job)
    if job["file"]:
        data["url"] = f"/outputs/{job['file']}"
    if job.get("original_file"):
        data["original_url"] = f"/outputs/{job['original_file']}"
    return jsonify(data)


@app.route("/outputs/<path:name>")
def outputs(name):
    return send_from_directory(OUTPUT_DIR, name, as_attachment=request.args.get("dl") == "1")


if __name__ == "__main__":
    import ffmpeg_setup
    ffmpeg_setup.add_to_path()
    print("បើកកម្មវិធីនៅ http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
