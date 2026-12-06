"""ឧបករណ៍ម្ចាស់ — បង្កើតសំឡេងពន្យល់មេរៀន (tutorial/01.mp3 …) ពីអត្ថបទក្នុង tutorial.STEPS ដោយ Kiri TTS។

    set KIRI_API_KEY=sk-...        (key មិនរក្សាទុកក្នុងឯកសារណាទេ)
    python make_tutorial_audio.py [ឈ្មោះសំឡេង] [--all]

គ្មាន --all → បង្កើតតែជំហានដែលអត្ថបទប្តូរ (tutorial/audio.json ចងចាំ)។ មិនផ្ញើទៅអតិថិជនទេ (publish.py រំលង)។
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request

import tutorial

URL = "https://api.kiritts.com/v1/audio/speech"


def spoken(text):
    """ដកសញ្ញា/emoji ដែលមិនគួរអាន"""
    text = re.sub(r"[①②③④▶◀✅👋🎉·—📖]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def main():
    key = os.environ.get("KIRI_API_KEY", "").strip()
    if not key:
        sys.exit("ត្រូវការ KIRI_API_KEY ក្នុង environment")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    voice = args[0] if args else "Maly"
    os.makedirs(tutorial.DIR, exist_ok=True)
    state_file = os.path.join(tutorial.DIR, "audio.json")
    try:
        state = json.load(open(state_file, encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    made = 0
    steps = [(p, n, s) for p, guide in tutorial.GUIDES.items() for n, s in enumerate(guide, 1)]
    for prefix, n, (_, _, title, text) in steps:
        say = spoken(text)
        tag = hashlib.sha256(f"{voice}|{say}".encode("utf-8")).hexdigest()[:16]
        out = os.path.join(tutorial.DIR, f"{prefix}{n:02d}.mp3")
        sid = f"{prefix}{n}"
        if "--all" not in sys.argv and state.get(sid) == tag and os.path.isfile(out):
            continue
        body = json.dumps({"model": "kiritts", "input": say, "voice": voice, "response_format": "mp3"}).encode("utf-8")
        req = urllib.request.Request(URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "tutorial-audio"})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = resp.read()
        except urllib.error.HTTPError as e:
            sys.exit(f"ជំហាន {sid}: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}")
        if len(data) < 2000:
            sys.exit(f"ជំហាន {sid}: ចម្លើយខ្លីពេក ({len(data)} bytes) {data[:200]!r}")
        tmp = out + ".src"
        with open(tmp, "wb") as f:
            f.write(data)
        # Kiri ផ្ញើ ~768 kbps → បង្រួមជា mono 64 kbps (តូចជាង ~12 ដង · សំឡេងនិយាយនៅច្បាស់)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", tmp, "-ac", "1", "-ar", "44100",
                        "-c:a", "libmp3lame", "-b:a", "64k", out], check=True)
        os.remove(tmp)
        state[sid] = tag
        made += 1
        print(f"{prefix}{n:02d}.mp3  {len(data) // 1024:4d} KB  {len(say)} តួ  {title}", flush=True)
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
    print(f"រួច — បង្កើត {made} / {len(steps)} (សំឡេង {voice})")


if __name__ == "__main__":
    main()
