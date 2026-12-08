"""✨ Simple Auto — Folder រឿង (Part ច្រើន) → SRT (SenseVoice) → បកប្រែខ្មែរ (Bayon/Gemini) → Merge →
សំឡេង Edge TTS → វីដេអូ។

ធ្វើម្តងមួយរឿង (មិនស្របគ្នា) — model ស្តាប់ / លុបការនិយាយ មិនប្រជែង GPU គ្នា (VRAM ពេញ → Windows ប្រើ RAM
ជំនួស ហើយយឺតខ្លាំងដូចគាំង)។ GUI អាន state[] (មិនមែន thread-safe ពេញលេញ តែគ្រប់គ្រាន់សម្រាប់បង្ហាញ)។
"""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback

import funasr_srt
import srt_dub
import transcribe
import video_dub
import video_merge
import vocal_remove
import voice_gender
import whisper_srt

WHISPER_MODEL = "large-v3-turbo"  # GPU: លឿន និងច្បាស់ជាង SenseVoice (ពាក្យខ្លីៗ មិនបាត់)
import perf  # noqa: E402

ROUTER_WORKERS = 4  # Server ផ្ទាល់ខ្លួន (Router តាម Chrome): សំណើស្របគ្នា ≤ ចំនួនគណនី Gemini (4–5)

# លំដាប់: SRT + បកប្រែមុន រួចទើប Merge (បកប្រែបរាជ័យ → មិនខាតពេល Merge)
STAGES = [("asr", "📝 SRT"), ("translate", "🌐 ខ្មែរ"), ("merge", "🧩 Merge"), ("tts", "🔊 សំឡេង"),
          ("video", "🎬 វីដេអូ")]
WEIGHTS = {"asr": 15, "translate": 15, "merge": 5, "tts": 35, "video": 30}  # សម្រាប់ % សរុបនៃរឿងមួយ
_KHMER = re.compile(r"[ក-៿]")
_CJK = re.compile(r"[㐀-鿿぀-ヿ가-힯]")


def _read_srt(path):
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return srt_dub.parse_srt(f.read())


def _poll(job_id, on_tick, stop):
    """រង់ចាំ job (srt_dub.jobs) ចប់ — on_tick(job) រាល់ 0.3វិ"""
    while True:
        job = srt_dub.jobs[job_id]
        on_tick(job)
        if job["status"] == "done":
            return job
        if job["status"] == "error":
            raise RuntimeError(job["error"])
        if stop.is_set():
            raise InterruptedError
        time.sleep(0.3)


def _write_srt(path, cues, field="text"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for i, c in enumerate(cues, 1):
            # "(ស្រី) ..." / "(ប្រុស) ..." — srt_dub.parse_srt អានភេទវិញ (ប្រើឡើងវិញពេលក្រោយ មិនសួរ Gemini ម្តងទៀត)
            label = transcribe.GENDER_LABEL.get(c.get("gender") or "")
            text = f"({label}) {c[field]}" if label else c[field]
            f.write(f"{i}\n{transcribe._fmt(c['start'] / 1000)} --> {transcribe._fmt(c['end'] / 1000)}\n{text}\n\n")


THUMB_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _flatten(top, story_dir, folder, name_base, parts):
    """មិន Merge: លទ្ធផលរបស់ Part មួយ (story_dir/<folder>/…) → លើកមក story_dir ផ្ទាល់ ឱ្យ Part ទាំងអស់នៅ Folder តែមួយ
    partNN.mp4 (កាត់ជាផ្នែក) → <Part>_partNN.mp4 កុំឱ្យជាន់ឈ្មោះគ្នា · ត្រឡប់ (folder ធៀប top, parts ដែលកែ path)"""
    dest = os.path.join(story_dir, folder)
    rel = os.path.relpath(story_dir, top).replace(os.sep, "/")
    renamed = {}
    for f in sorted(os.listdir(dest)):
        new = f"{name_base}_{f}" if re.fullmatch(r"part\d+\.mp4", f) else f
        shutil.move(os.path.join(dest, f), os.path.join(story_dir, new))
        renamed[f] = new
    try:
        os.rmdir(dest)
    except OSError:
        pass
    return rel, [dict(p, name=renamed.get(p["name"], p["name"]), path=f"{rel}/{renamed.get(p['name'], p['name'])}")
                 for p in parts]


def _copy_thumbs(src, dest):
    """Thumbnail (រូបភាព) ក្នុង Folder វីដេអូដើម → ចម្លងទៅ Folder លទ្ធផលរបស់រឿង · មានរួច → រំលង · ត្រឡប់ចំនួនដែលចម្លង"""
    n = 0
    try:
        names = sorted(os.listdir(src))
    except OSError:
        return 0
    for name in names:
        path, target = os.path.join(src, name), os.path.join(dest, name)
        if os.path.splitext(name)[1].lower() not in THUMB_EXT or not os.path.isfile(path) or os.path.exists(target):
            continue
        try:
            shutil.copy2(path, target)
            n += 1
        except OSError:
            pass
    return n


class Pipeline:
    def __init__(self, stories, opts):
        """stories = [{"folder", "videos", "srts"}] · opts: key, model, engine, lang, dub (dict សម្រាប់
        backend._dub_setup ដោយគ្មាន cues), dub_setup (function), out_dir, orig_volume, part_sec, overlays, ads,
        keep_full"""
        self.stories, self.opts = stories, opts
        self.state = [{"name": os.path.basename(s["folder"]), "status": "waiting", "stage": None, "stage_pct": 0,
                       "pct": 0, "msg": "", "out": None, "lines": 0, "t0": None, "t1": None, "notes": []}
                      for s in stories]
        self.stop = threading.Event()
        self.t0 = time.time()
        self.finished = False
        self.log = []  # (ពេល, សារ) — GUI បង្ហាញ
        self.sep = {}  # រឿង → (job លុបការនិយាយ, ឯកសារភ្លេង)
        self.vocals = {}  # រឿង → សំឡេងនិយាយសុទ្ធ (Demucs) — Gemini ស្តាប់ភេទច្បាស់ជាង
        self.span = {}  # រឿង → (Part ទី k, ចំនួន n) ពេលធ្វើម្តងមួយ Part (មិន Merge) — % សរុបរួមគ្នា

    # ---------- progress ----------
    def _set(self, i, stage, pct, msg=None):
        st = self.state[i]
        pct = max(0, min(100, int(pct)))
        k, n = self.span.get(i, (0, 1))
        if n > 1 and msg is not None:
            msg = f"Part {k + 1}/{n} · {msg}" if msg else f"Part {k + 1}/{n}"
        if (stage, pct, msg) != (st["stage"], st["stage_pct"], st["msg"] if msg is None else msg):
            st["since"] = time.time()  # វឌ្ឍនភាពចុងក្រោយ — GUI បង្ហាញ "⏳ កំពុងរង់ចាំ Xs" ពេលយូរ
        st["stage"], st["stage_pct"] = stage, pct
        if msg is not None:
            st["msg"] = msg
        order = [s for s, _ in STAGES]
        done = sum(WEIGHTS[s] for s in order[:order.index(stage)])
        st["pct"] = int((100 * k + done + WEIGHTS[stage] * st["stage_pct"] / 100) / n)

    def _say(self, msg):
        self.log.append((time.time(), msg))

    def overall(self):
        """% សរុបនៃរឿងទាំងអស់"""
        if not self.state:
            return 100
        return int(sum(100 if s["status"] in ("done", "failed") else s["pct"] for s in self.state) / len(self.state))

    # ---------- run ----------
    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        """ម្តងមួយរឿង: SRT → ខ្មែរ → Merge → សំឡេង → វីដេអូ ហើយទើបរឿងបន្ទាប់"""
        try:
            for i in range(len(self.stories)):
                if self.stop.is_set():
                    break
                st = self.state[i]
                st.update(status="running", t0=time.time(), since=time.time())
                tmp = tempfile.mkdtemp(prefix="simple_")
                from app import usage as ai_usage
                used0 = dict(ai_usage)  # token OpenAI មុនរឿងនេះ → គណនាចំណាយរបស់រឿង
                try:
                    for k, sub in enumerate(self._units(i)):
                        if k:  # Part បន្ទាប់ → ថតបណ្តោះអាសន្នថ្មី (Part មុនលុបចេញ)
                            shutil.rmtree(tmp, ignore_errors=True)
                            tmp = tempfile.mkdtemp(prefix="simple_")
                            self.sep.pop(i, None)
                            self.vocals.pop(i, None)
                        self.span[i] = (k, len(self._units(i)))
                        video, cues = self._prepare(i, tmp, sub)
                        if self.stop.is_set():
                            raise InterruptedError
                        self._dub(i, video, cues, sub["name"])
                    st.update(status="done", t1=time.time())
                    tokens = ai_usage["input"] + ai_usage["output"] - used0["input"] - used0["output"]
                    if tokens:  # OpenAI → ចំណាយរឿងនេះ (តាមតម្លៃ model) ក្នុងកំណត់ចំណាំ + auto.log
                        st["notes"].append(f"📊 OpenAI {tokens:,} token ≈ ${ai_usage['cost'] - used0['cost']:.3f}")
                        st["msg"] += f" · {tokens:,} token ≈ ${ai_usage['cost'] - used0['cost']:.3f}"
                    self._say(f"✓ {st['name']}: {st['msg']}")
                except InterruptedError:
                    st.update(status="waiting", msg="បានបញ្ឈប់")
                    break
                except Exception as e:  # noqa: BLE001
                    st.update(status="failed", msg=str(e)[-300:], t1=time.time(),
                              trace=traceback.format_exc()[-3000:])
                    self._say(f"✕ {st['name']}: {str(e)[-200:]}")
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
        finally:
            for st in self.state:  # ឈប់មុនដល់ → រឿងដែលមិនទាន់ធ្វើ
                if st["status"] == "running":
                    st.update(status="waiting", msg="បានបញ្ឈប់")
            self.finished = True

    def _units(self, i):
        """អ្វីដែលធ្វើជាវីដេអូមួយៗ: Merge (ដើម) → រឿងទាំងមូលតែមួយ · មិន Merge → Part នីមួយៗដាច់ដោយឡែក
        (SRT របស់ Part = ឯកសារ .srt ឈ្មោះដូច Part នោះ · SRT ខ្មែរ/ភាសាដើមរក្សាទុកតាមឈ្មោះ Part)"""
        story, st = self.stories[i], self.state[i]
        if self.opts.get("merge", True) or len(story["videos"]) <= 1:
            return [dict(story, name=st["name"])]
        by_stem = {os.path.splitext(os.path.basename(s))[0].lower(): s for s in story["srts"]}
        units = []
        for v in story["videos"]:
            stem = os.path.splitext(os.path.basename(v))[0]
            srt = by_stem.get(stem.lower())
            units.append({"folder": story["folder"], "videos": [v], "srts": [srt] if srt else [], "name": stem})
        return units

    # ---------- ជំហាន 1–3: SRT → ខ្មែរ → Merge ----------
    def _merge(self, i, videos, tmp):
        """Merge Part ទាំងអស់ (ចម្លងផ្ទាល់ — លឿន) → វីដេអូបណ្តោះអាសន្ន សម្រាប់ដាក់សំឡេង"""
        st = self.state[i]
        self._set(i, "merge", 0, f"Merge {len(videos)} Part...")
        job = video_merge.start_job(videos, tmp, "merged", False, [], faststart=False)  # បណ្តោះអាសន្ន
        m = _poll(job, lambda j: self._set(i, "merge", j["done"]), self.stop)
        if m.get("mode") == "reencode":
            st["notes"].append("Part មានទម្រង់ខុសគ្នា → encode ឡើងវិញ")
        self._set(i, "merge", 100, "")
        return os.path.join(tmp, m["file"])

    def _listen_audio(self, i, videos, tmp):
        """សំឡេងរបស់ Part ទាំងអស់ត​គ្នា (គ្មានរូបភាព) សម្រាប់ស្តាប់មុន Merge — Part នីមួយៗវែងស្មើវីដេអូរបស់វា
        (apad + -t ដូច video_merge) ដូច្នេះពេលវេលា SRT ត្រូវនឹងវីដេអូ Merge ក្រោយ · បរាជ័យ → None (Merge សិន)
        លុបការនិយាយ/សម្អាតសំឡេង → stereo 48k (ភ្លេងប្រើក្នុងវីដេអូចុងក្រោយ) · បើមិនដូច្នេះ mono 16k (តូច លឿន)"""
        from concurrent.futures import ThreadPoolExecutor
        import ffmpeg_setup
        ffmpeg_setup.add_to_path()
        o, n = self.opts, len(videos)
        fmt = ["-ar", "48000", "-ac", "2"] if o.get("novocal") or o.get("clean_voice") else ["-ar", "16000", "-ac", "1"]
        self._set(i, "asr", 0, f"រៀបចំសំឡេង {n} Part (មិនទាន់ Merge)...")
        try:
            infos = video_merge.probe_all(videos)
            parts, done = [os.path.join(tmp, f"listen{k:04d}.wav") for k in range(n)], [0]

            def one(k):
                if self.stop.is_set():
                    raise InterruptedError
                src = (["-i", videos[k], "-map", "0:a:0", "-af", "apad"] if infos[k]["audio"]
                       else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"])
                r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *src, "-vn",
                                    "-t", f"{infos[k]['duration']:.3f}", *fmt, "-c:a", "pcm_s16le", parts[k]],
                                   capture_output=True, creationflags=whisper_srt._NO_WINDOW)
                if r.returncode or r.stderr.strip():  # ffmpeg ខ្លះរាយការណ៍ error តែ exit 0
                    raise RuntimeError(r.stderr.decode("utf-8", "replace")[-200:])
                done[0] += 1
                self._set(i, "asr", 0, f"រៀបចំសំឡេង Part {done[0]}/{n} (មិនទាន់ Merge)")
            with ThreadPoolExecutor(4) as ex:
                list(ex.map(one, range(n)))
            lst, out = os.path.join(tmp, "listen.txt"), os.path.join(tmp, "listen.flac")
            with open(lst, "w", encoding="utf-8") as f:
                for p, info in zip(parts, infos):  # duration ច្បាស់លាស់ → ទីតាំង Part ត្រឹមត្រូវ (កុំឱ្យ ffmpeg ប៉ាន់)
                    f.write("file '" + p.replace("'", "'\\''") + "'\n" + f"duration {info['duration']:.3f}\n")
            r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat",
                                "-safe", "0", "-i", lst, "-c:a", "flac", "-compression_level", "0", out],
                               capture_output=True, creationflags=whisper_srt._NO_WINDOW)
            if r.returncode or r.stderr.strip():  # ffmpeg ខ្លះរាយការណ៍ error តែ exit 0
                raise RuntimeError(r.stderr.decode("utf-8", "replace")[-200:])
            for p in parts:
                os.remove(p)
            return out
        except InterruptedError:
            raise
        except Exception as e:  # noqa: BLE001
            self.state[i]["notes"].append(f"រៀបចំសំឡេងមុន Merge មិនបាន ({str(e)[:80]}) — Merge សិន")
            return None

    def _prepare(self, i, tmp, sub=None):
        st, o = self.state[i], self.opts
        story = sub or dict(self.stories[i], name=st["name"])
        name, folder, videos = story["name"], story["folder"], story["videos"]
        # ផ្ទុក model ស្តាប់ទុកមុន កំឡុងពេល Merge (មិនធ្វើពេលត្រូវ Demucs មុន — វាត្រូវការ VRAM · ឬ SRT មានស្រាប់)
        if (o["engine"] in funasr_srt.ENGINES and not (o.get("clean_voice") or o.get("novocal"))
                and not self._existing_srt(story)
                and not os.path.exists(os.path.join(folder, "SRT_ភាសាដើម", f"{name}.srt"))):
            funasr_srt.prewarm(o["engine"])
        # Part ច្រើន: មិនទាន់ Merge — ស្តាប់ពីសំឡេងត​គ្នា (listen) · Merge ធ្វើក្រោយ SRT + បកប្រែ (merged())
        box = {"video": videos[0] if len(videos) == 1 else None, "listen": None}

        def merged():
            if box["video"] is None:
                box["video"] = self._merge(i, videos, tmp)
            else:
                self._set(i, "merge", 100)
            return box["video"]

        def listen():  # ប្រភពសំឡេងសម្រាប់ស្តាប់ / Demucs / ចាប់ភេទ
            if box["video"] is not None:
                return box["video"]
            if box["listen"] is None:
                box["listen"] = self._listen_audio(i, videos, tmp) or merged()
            return box["listen"]

        # 2) SRT — មានស្រាប់ក្នុង Folder? (ខ្មែរ → ប្រើភ្លាម · ភាសាដើម → បកប្រែតែប៉ុណ្ណោះ)
        cues = self._existing_srt(story)
        km_path = os.path.join(folder, f"{name}.srt")
        orig_path = os.path.join(folder, "SRT_ភាសាដើម", f"{name}.srt")
        if cues and _KHMER.search("".join(c["text"] for c in cues[:30])):
            st["notes"].append("ប្រើ SRT ខ្មែរដែលមានស្រាប់")
            self._set(i, "translate", 100, f"SRT ខ្មែរមានស្រាប់ ({len(cues)} បន្ទាត់)")
            st["lines"] += len(cues)
            video = merged()
            self._start_novocal(i, video, tmp)
            return video, cues
        if not cues and os.path.exists(orig_path):  # បានស្តាប់រួចពីមុន (ឧ. បកប្រែបរាជ័យ)
            cues = _read_srt(orig_path)
        if cues:
            st["notes"].append("ប្រើ SRT ភាសាដើមដែលមានស្រាប់ (មិនស្តាប់ម្តងទៀត)")
            self._set(i, "asr", 100, f"SRT ភាសាដើមមានស្រាប់ ({len(cues)} បន្ទាត់)")
        else:
            out = os.path.join(tmp, "orig.srt")
            asr_src = self._clean_voice(i, listen(), tmp) if o.get("clean_voice") or o.get("novocal") else listen()
            from app import hears_audio
            if o["engine"] == "gemini_only" and hears_audio(o["key"]):  # Gemini ស្តាប់ + បកប្រែ + ភេទ ក្នុងជំហានតែមួយ
                km = self._gemini_only(i, listen(), asr_src, tmp, km_path, orig_path)
                return merged(), km
            if o["engine"] == "gemini_only":  # Server ផ្ទាល់ខ្លួនមិនស្តាប់សំឡេង → Whisper + Gemini ជំនួស
                st["notes"].append("Server ផ្ទាល់ខ្លួនមិនស្តាប់សំឡេង — ប្រើ Whisper ស្តាប់ជំនួស")
            self._set(i, "asr", 0, "កំពុងបើក model ស្តាប់...")
            if o["engine"] in ("whisper", "gemini", "gemini_only"):  # process ដាច់ដោយឡែក → ចប់ហើយ VRAM ទំនេរវិញ
                # PC ខ្សោយគ្មានកាត NVIDIA: turbo លើ CPU យឺតជាងវីដេអូច្រើនដង → small
                wmodel = "small" if (perf.low_spec() or perf.fast()) and not whisper_srt.has_nvidia() else WHISPER_MODEL
                job = whisper_srt.start_job(asr_src, out, wmodel, o["lang"], o.get("gpu", True))
            else:
                job = funasr_srt.start_job(asr_src, out, o["engine"], o["lang"])

            def tick(j):
                if j["status"] == "download" and not j["done"]:
                    self._set(i, "asr", 0, "កំពុងបើក model ស្តាប់...")
                elif j["status"] == "download":
                    self._set(i, "asr", 0, f"ទាញយក model (ម្តងគត់) {j['done']}%")
                elif j["status"] == "load":
                    self._set(i, "asr", 0, "កំពុងបើក model ស្តាប់...")
                else:
                    self._set(i, "asr", 100 * j["done"] / max(j["total"], 1),
                              f"កំពុងស្តាប់ ({'GPU' if 'cuda' in (j.get('device') or '') else 'CPU'})")
            j = _poll(job, tick, self.stop)
            st["notes"] += j.get("warnings", [])[:1]  # ឧ. GPU ប្រើមិនបាន → CPU
            if o["engine"] not in ("whisper", "gemini", "gemini_only") and o.get("novocal"):
                funasr_srt.stop_servers()  # ដោះ VRAM ឱ្យ Demucs
            cues = _read_srt(out)
            if not cues:
                raise RuntimeError("រកមិនឃើញការនិយាយក្នុងវីដេអូ")
            try:  # រក្សាទុកភាសាដើម — ពេលក្រោយមិនចាំបាច់ស្តាប់ម្តងទៀត
                _write_srt(orig_path, cues)
            except OSError:
                pass

        if o.get("novocal"):
            self._start_novocal(i, listen(), tmp)  # ស្របពេលជាមួយការបកប្រែ + TTS (បណ្តាញ មិនប្រើ GPU)

        from app import gemini_post, hears_audio
        if o["engine"] in ("gemini", "gemini_only"):  # 3) ភេទ ស្រី/ប្រុស + កែពាក្យ + បកប្រែ
            voice_src = self.vocals.get(i) or listen()
            if hears_audio(o["key"]):  # Gemini ស្តាប់សំឡេង (Relay / Bayon / Google) — ម្តងតែមួយ
                def window_done(done, total):
                    self._set(i, "translate", 100 * done / total, f"Gemini ស្តាប់ + ចាប់ភេទ + បកប្រែ {done}/{total}")
                self._set(i, "translate", 0, f"Gemini ស្តាប់ + ចាប់ភេទ ស្រី/ប្រុស ({len(cues)} បន្ទាត់)...")
                km = transcribe.gemini_voice_lines(voice_src, cues, "km", o["key"], o["model"], gemini_post,
                                                   on_window=window_done)
            else:  # Server ផ្ទាល់ខ្លួន (Router) មិនបាន upload សំឡេងទៅ Gemini → បកប្រែអត្ថបទ · ភេទតាម pitch ខាងក្រោម
                st["notes"].append("Server ផ្ទាល់ខ្លួនមិនស្តាប់សំឡេង — ចាប់ភេទតាមកម្ពស់សំឡេង (pitch) លើកុំព្យូទ័រ")
                km = self._translate_text(i, cues, o, gemini_post)
            km = self._finish_km(i, km, voice_src, km_path, orig_path)
            return merged(), km

        km = self._translate_text(i, cues, o, gemini_post)  # 3) បកប្រែអត្ថបទ (ដុំៗស្របគ្នា)
        try:
            _write_srt(km_path, km)
        except OSError:
            pass
        st["lines"] += len(km)
        self._set(i, "translate", 100, f"បកប្រែរួច {len(km)} បន្ទាត់")
        return merged(), km

    def _finish_km(self, i, km, voice_src, km_path, orig_path):
        """បន្ទាត់ខ្មែរ (+ភេទ) → បំពេញភេទដែលខ្វះតាម pitch · រក្សាទុក SRT ភាសាដើម + ខ្មែរ · កំណត់ចំណាំ"""
        st = self.state[i]
        if any(c["gender"] is None for c in km):  # Gemini មិនប្រាប់ (ឬមិនប្រាកដ) → pitch លើកុំព្យូទ័រផ្ទាល់
            self._set(i, "translate", 99, "ចាប់ភេទតាមកម្ពស់សំឡេង...")
            try:
                audio = whisper_srt._load_audio(voice_src)
                if isinstance(audio, str):
                    raise RuntimeError("ffmpeg")
                for c, g in zip(km, voice_gender.detect(audio, km)):
                    if c["gender"] is None:
                        c["gender"] = g
            except Exception as e:  # noqa: BLE001 — គ្មានភេទ → សំឡេងដែលជ្រើស (មិនបញ្ឈប់រឿង)
                st["notes"].append(f"ចាប់ភេទតាម pitch មិនបាន ({str(e)[:60]})")
        try:
            _write_srt(orig_path, km, "original")
            _write_srt(km_path, km)
        except OSError:
            pass
        st["lines"] += len(km)
        female = sum(c["gender"] == "female" for c in km)
        male = sum(c["gender"] == "male" for c in km)
        st["notes"].append(f"👩 ស្រី {female} · 👨 ប្រុស {male} បន្ទាត់")
        self._set(i, "translate", 100, f"បកប្រែរួច {len(km)} បន្ទាត់ (👩 {female} · 👨 {male})")
        return km

    def _gemini_only(self, i, video, asr_src, tmp, km_path, orig_path):
        """Gemini ស្តាប់សំឡេងផ្ទាល់ (គ្មាន Whisper · គ្មាន GPU) → SRT ភាសាដើម + ខ្មែរ + ភេទ ក្នុងសំណើតែមួយ
        (ដុំ 5 នាទី ស្របគ្នា) · ពេលវេលាអាចមិនសូវច្បាស់ជាង Whisper តែលឿន ហើយដើរលើកុំព្យូទ័រគ្មានកាត NVIDIA"""
        st, o = self.state[i], self.opts
        from app import gemini_post
        self._set(i, "asr", 0, "រៀបចំសំឡេងសម្រាប់ Gemini...")
        src = os.path.join(tmp, "gemini_src.mp3")  # transcribe លុបឯកសារប្រភពពេលចប់ → ចម្លងសំឡេងទៅ tmp សិន
        transcribe._extract_chunk(asr_src, 0, transcribe._duration(asr_src) + 1, src)
        self._set(i, "asr", 0, "Gemini ស្តាប់ + បកប្រែ + ចាប់ភេទ...")
        job = transcribe.start_job(src, o["key"], o["model"], True, "km", tmp, "gemini", gemini_post)
        j = _poll(job, lambda j: self._set(i, "asr", 100 * j["done"] / max(j["total"], 1),
                                           f"Gemini ស្តាប់ + បកប្រែ + ចាប់ភេទ {j['done']}/{j['total']} ដុំ"),
                  self.stop)
        km = j["cues"]
        if not km:
            raise RuntimeError("រកមិនឃើញការនិយាយក្នុងវីដេអូ")
        self._set(i, "asr", 100, "")
        self._start_novocal(i, video, tmp)
        self._set(i, "translate", 90, "")
        return self._finish_km(i, km, self.vocals.get(i) or video, km_path, orig_path)

    def _translate_text(self, i, cues, o, gemini_post):
        """បកប្រែបន្ទាត់ (អត្ថបទ) → cue ដដែល + original · gender រក្សាដូចដើម (None = មិនដឹង)"""
        total = -(-len(cues) // transcribe.TRANSLATE_BATCH)
        count = [0]

        def batch_done():
            count[0] += 1
            self._set(i, "translate", 100 * count[0] / total, f"កំពុងបកប្រែ {count[0]}/{total} ដុំ")
        self._set(i, "translate", 0, f"កំពុងបកប្រែ {len(cues)} បន្ទាត់...")
        from app import _custom_url, hears_audio
        # Server ផ្ទាល់ខ្លួន (Router តាម Chrome, គណនី 4–5) ឆ្លើយ 15វិ–5នាទី ក្នុងមួយសំណើ — ផ្ញើ 8 ស្របគ្នា
        # → ជួររង់ចាំវែង ហើយ timeout (សាក: 1390 បន្ទាត់ ជាប់ 35 នាទី រួចបរាជ័យ) → កាត់បន្ថយ
        # OpenAI / Relay (គ្មាន Server ផ្ទាល់ខ្លួន) ឆ្លើយលឿន → ស្របគ្នាពេញ
        workers = transcribe.WORKERS if hears_audio(o["key"]) or not _custom_url() else ROUTER_WORKERS
        texts = transcribe.translate_lines([c["text"] for c in cues], "km", o["key"], o["model"], gemini_post,
                                           on_batch=batch_done, workers=workers, title=self.state[i]["name"])
        return [dict(c, original=c["text"], text=t, gender=c.get("gender")) for c, t in zip(cues, texts)]

    def _clean_voice(self, i, video, tmp):
        """បំបែកសំឡេងនិយាយចេញពីភ្លេង (Demucs) មុនស្តាប់ — ចាប់បានការនិយាយតាមទូរស័ព្ទ / តិចៗក្រោមភ្លេង
        (សាក: សំឡេងទូរស័ព្ទក្រោមភ្លេង 5 → 22 បន្ទាត់) · ភ្លេង (គ្មានការនិយាយ) ប្រើឡើងវិញសម្រាប់ "លុបតែការនិយាយ"
        បរាជ័យ → ស្តាប់វីដេអូដើម (មិនបញ្ឈប់រឿង)"""
        bg = os.path.join(tmp, "novocal.flac")

        def tick(j):
            if j["status"] == "download":
                self._set(i, "asr", 0, f"ទាញយក model បំបែកសំឡេង (ម្តងគត់) {j['done']}%")
            elif j["status"] == "running":
                self._set(i, "asr", 0, f"បំបែកសំឡេងនិយាយចេញពីភ្លេង {100 * j['done'] // max(j['total'], 1)}%")
        try:
            job = vocal_remove.start_job(video, bg, keep_vocals=True)
            vocal_remove.wait(job, tick, self.stop)
        except InterruptedError:
            raise
        except Exception as e:  # noqa: BLE001
            self.state[i]["notes"].append(f"បំបែកសំឡេងមិនបាន ({str(e)[:80]}) — ស្តាប់វីដេអូដើម")
            return video
        if self.opts.get("novocal"):
            self.sep[i] = (job, bg)  # ចប់រួចហើយ → _start_novocal មិនធ្វើម្តងទៀត
        self.vocals[i] = os.path.splitext(bg)[0] + "_vocals.wav"
        return self.vocals[i]

    def _start_novocal(self, i, video, tmp):
        """លុបការនិយាយ (GPU) ក្រោយការស្តាប់ចប់ — រង់ចាំវាពេលដាក់ចូលវីដេអូ"""
        if self.opts.get("novocal") and i not in self.sep:
            bg = os.path.join(tmp, "novocal.flac")
            self.sep[i] = (vocal_remove.start_job(video, bg), bg)

    @staticmethod
    def _existing_srt(story):
        """SRT ក្នុង Folder: មួយ → ប្រើ · មួយក្នុងមួយ Part → ភ្ជាប់ដោយបន្ថែមរយៈពេល Part មុនៗ"""
        srts, videos = story["srts"], story["videos"]
        if not srts:
            return None
        if len(srts) > 1 and len(srts) == len(videos):
            cues, offset = [], 0
            for srt, video in zip(srts, videos):
                for c in _read_srt(srt):
                    cues.append(dict(c, start=c["start"] + offset, end=c["end"] + offset, index=len(cues) + 1))
                offset += int(video_dub.probe(video)[0] * 1000)
            return cues
        return _read_srt(srts[0])

    # ---------- ជំហាន 4–5: សំឡេង → វីដេអូ ----------
    def _dub(self, i, video, cues, name=None):
        st, o = self.state[i], self.opts
        args = o["dub_setup"](dict(o["dub"], cues=[dict(c, index=n) for n, c in enumerate(cues, 1)]))
        stamp = time.strftime('%Y%m%d_%H%M%S')
        out_dir = o["out_dir"]
        parted = bool(name and name != st["name"])
        try:  # ឈ្មោះរឿងវែង (ចិន + ខ្មែរ) លេចពីរដងក្នុងផ្លូវ → លើស 260 តួ → កាត់ឱ្យខ្លី
            from app import name_limit
            lim = name_limit(out_dir, 3 if parted else 2)
            _safe = o["safe_name"]
            o = dict(o, safe_name=lambda s: _safe(s, lim))
        except (ImportError, TypeError):
            pass
        if parted:  # មិន Merge → Part ទាំងអស់ក្នុង Folder តែមួយ: Output/<រឿង>_dub_<ពេល>/EP01.mp4 …
            if not st.get("out"):
                st["out"] = os.path.join(out_dir, f"{o['safe_name'](st['name']) or 'video'}_dub_{stamp}")
            out_dir, name_base = st["out"], o["safe_name"](name) or f"part{self.span.get(i, (0, 1))[0] + 1}"
        else:
            name_base = f"{o['safe_name'](st['name']) or 'video'}_dub_{stamp}"

        def post(job, pcm):
            bg = None
            if i in self.sep:
                sub, path = self.sep[i]
                bg = video_dub.separate_vocals(video, path, job, sub)
            job["folder"], job["parts"] = video_dub.mix_and_split(
                video, pcm, args["cues"], out_dir, name_base, o["orig_volume"], o["part_sec"], job,
                o["overlays"], o["ads"], o["keep_full"], bg_audio=bg, duck=o.get("duck", 0), blur=o.get("blur"))
            if out_dir != o["out_dir"]:  # Folder របស់ Part (EP01/ ឬ EP01_parts/) → លើកឯកសារឡើងមក Folder រឿង
                job["folder"], job["parts"] = _flatten(o["out_dir"], out_dir, job["folder"], name_base, job["parts"])

        self._set(i, "tts", 0, f"កំពុងបញ្ចូលសំឡេង 0/{len(args['cues'])}")
        job = srt_dub.start_job(**args, post=post)

        def tick(j):
            if j["status"] == "running":
                self._set(i, "tts", 100 * j["done"] / max(j["total"], 1),
                          f"កំពុងបញ្ចូលសំឡេង {j['done']}/{j['total']}")
            elif j["status"] == "mixing":
                self._set(i, "tts", 100, "កំពុងតម្រឹមពេលវេលា...")
            elif j["status"] == "separating":
                self._set(i, "video", 0, j.get("sep_msg") or "កំពុងលុបការនិយាយ...")
            elif j["status"] == "video":
                self._set(i, "video", j.get("stage_pct", 0), "កំពុងដាក់សំឡេងចូលវីដេអូ" +
                          (" + កាត់ជាផ្នែក" if o["part_sec"] else "") + "...")
        j = _poll(job, tick, self.stop)
        st["out"] = os.path.join(o["out_dir"], j["folder"])
        _copy_thumbs(self.stories[i]["folder"], st["out"])
        parts = len(j.get("parts") or [])
        # វីដេអូពេញ (សម្រាប់ Upload ទៅ Google Drive): _full.mp4 ពេលកាត់ជាផ្នែក ឬវីដេអូតែមួយ
        if j.get("full"):
            st["full_file"] = os.path.join(out_dir, j["full"])  # _full.mp4 នៅ out_dir ផ្ទាល់ (Folder រឿង ពេលមិន Merge)
        elif parts == 1:
            st["full_file"] = os.path.join(o["out_dir"], j["parts"][0]["path"])
        if st.get("full_file"):  # មិន Merge → វីដេអូមួយក្នុងមួយ Part — Upload ទាំងអស់
            st.setdefault("full_files", []).append(st["full_file"])
        self._set(i, "video", 100, f"{parts} ផ្នែក · {st['lines']} បន្ទាត់" if parts > 1 else f"{st['lines']} បន្ទាត់")
        # ការព្រមានសំខាន់ៗប៉ុណ្ណោះ (មិនមែន "ពន្យារ 0.0s" ដែលមិនមានន័យ)
        st["notes"] += [w for w in j.get("warnings", []) if "ត្រូវបានពន្យារ" not in w][:3]
