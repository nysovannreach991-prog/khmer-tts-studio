"""🎤 លុបសំឡេងនិយាយចេញពីវីដេអូ — រក្សាភ្លេង និងសូរផ្សេងៗ (Demucs htdemucs, Meta)។

ប្រើពេល Dub: សំឡេងខ្មែរ + ភ្លេងដើម (មិនឮការនិយាយភាសាចិន) ជំនួសការ Mute ទាំងអស់។
ដំណើរការក្នុង process កូន (torch ធំ — មិនផ្ទុកក្នុងកម្មវិធី) · ធ្វើម្តងមួយដុំ 60វិ (វីដេអូ 2 ម៉ោងក៏មិនអស់ RAM)
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid

# process កូន (python <ឯកសារនេះ>.py) លើ Python embedded (._pth) — Folder របស់ script មិនស្ថិតក្នុង sys.path
# → រកម៉ូឌុលកម្មវិធី (whisper_srt, ffmpeg_setup ...) មិនឃើញ · បន្ថែមវាដោយខ្លួនឯង
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import whisper_srt as ws

MODEL = "htdemucs"
MODEL_MB = 85
TORCH_HOME = os.path.join(ws.DATA_DIR, "torch")
SR = 44100
CHUNK = 60          # វិនាទី ក្នុងមួយដុំ
CONTEXT = 3         # វិនាទី បរិបទសងខាង (កាត់ចោលពេលភ្ជាប់) — កុំឱ្យឮព្រំដែនដុំ
# demucs + openunmix ត្រូវ --no-deps (បើមិនដូច្នេះ pip ទាញ torchaudio/torch CPU មកជាន់ torch CUDA)
INSTALL = [["torch", "dora-search", "einops", "julius", "lameenc"], ["--no-deps", "demucs>=4", "openunmix"]]


def installed():
    import importlib.util as u
    return all(u.find_spec(m) for m in ("torch", "demucs", "julius", "einops", "dora"))


def install(on_line=None):
    for packages in INSTALL:
        ws.pip_install(packages, on_line)
    import funasr_srt
    funasr_srt.ensure_gpu_torch(on_line)  # "torch" ពី PyPI ជាកំណែ CPU → Demucs យឺត


def _need_space(media, folder, streams):
    """Disk ពេញពាក់កណ្តាលការងារ → ffmpeg ចេញដោយលេខកូដ -28 ដែលគ្មានអ្នកណាយល់ → ពិនិត្យមុន ប្រាប់ជាភាសាខ្មែរ"""
    import shutil
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", media],
                             capture_output=True, text=True, timeout=60, creationflags=ws._NO_WINDOW).stdout
        need = float(out.strip() or 0) * SR * 4 * streams * 1.15 + 200e6
        free = shutil.disk_usage(folder).free
    except (OSError, ValueError, subprocess.SubprocessError):
        return
    if free < need:
        drive = os.path.splitdrive(os.path.abspath(folder))[0] or folder
        raise RuntimeError(f"Error: ដ្រាយ {drive} ពេញ — លុបការនិយាយត្រូវការទំនេរ {need / 1e9:.1f} GB "
                           f"(នៅសល់ {free / 1e9:.1f} GB)។ សូមលុបឯកសារខ្លះចេញពីដ្រាយ {drive} រួចធ្វើម្តងទៀត")


# ---------------- process កូន ----------------

def _separate(media, out_audio, keep_vocals):
    """media → out_audio (ភ្លេង/សូរ គ្មានការនិយាយ) [+ <out>_vocals.wav]"""
    import numpy as np
    os.environ["TORCH_HOME"] = TORCH_HOME
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    def say(**msg):
        print(json.dumps(msg, ensure_ascii=False), flush=True)

    device = ws.torch_device(torch)
    say(phase="load", device=device)
    model = get_model(MODEL)
    model.to(device).eval()
    vocals_idx = model.sources.index("vocals")
    import ffmpeg_setup
    ffmpeg_setup.add_to_path()
    _need_space(media, tempfile.gettempdir(), 3 if keep_vocals else 2)
    tmp = tempfile.mkdtemp(prefix="novocal_")
    try:
        # សំឡេងទាំងមូលនៅលើ disk (memmap) មិនមែន RAM — 16-bit: ពាក់កណ្តាលទំហំ float (រឿង 2 ម៉ោង: 3.8 GB ជំនួស 7.6 GB)
        raw = os.path.join(tmp, "in.s16")
        subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", media, "-vn",
                        "-ac", "2", "-ar", str(SR), "-f", "s16le", raw], check=True, creationflags=ws._NO_WINDOW)
        audio = np.memmap(raw, dtype=np.int16, mode="r").reshape(-1, 2)
        n = len(audio)
        say(phase="run", total=round(n / SR, 1), device=device)
        outs = {"bg": open(os.path.join(tmp, "bg.s16"), "wb")}
        if keep_vocals:
            outs["vocals"] = open(os.path.join(tmp, "vocals.s16"), "wb")

        def pcm(t):  # float → 16-bit
            return (t.T.contiguous().float().clamp(-1, 1) * 32767).round().short().cpu().numpy().tobytes()
        step, ctx = CHUNK * SR, CONTEXT * SR
        for start in range(0, n, step):
            a, b = max(0, start - ctx), min(n, start + step + ctx)
            x = torch.from_numpy(np.ascontiguousarray(audio[a:b].T)).to(device).float() / 32768
            ref = x.mean(0)
            mean, std = ref.mean(), ref.std() + 1e-8
            with torch.no_grad():
                y = apply_model(model, ((x - mean) / std)[None], device=device, split=True, overlap=0.25,
                                progress=False)[0] * std + mean
            keep = slice(start - a, start - a + min(step, n - start))
            vocals = y[vocals_idx][:, keep]
            bg = (x[:, keep] - vocals)  # ដើម − ការនិយាយ = ភ្លេង + សូរ (រក្សាគុណភាពដើមល្អជាងបូក stem)
            outs["bg"].write(pcm(bg))
            if keep_vocals:
                outs["vocals"].write(pcm(vocals))
            say(progress=round(min(start + step, n) / SR, 1))
        for f in outs.values():
            f.close()
        del audio
        for key, dst in [("bg", out_audio)] + ([("vocals", os.path.splitext(out_audio)[0] + "_vocals.wav")]
                                               if keep_vocals else []):
            subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le",
                            "-ar", str(SR), "-ac", "2", "-i", os.path.join(tmp, f"{key}.s16"), dst],
                           check=True, creationflags=ws._NO_WINDOW)
        say(done=1)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- process មេ ----------------

def _model_mb():
    total = 0
    for root, _, files in os.walk(TORCH_HOME):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total / 1e6


def start_job(media, out_audio, keep_vocals=False):
    """→ job (srt_dub.jobs): download → load → running (done/total វិនាទី) → done · out_audio = ភ្លេងគ្មានការនិយាយ"""
    from srt_dub import jobs
    job_id = uuid.uuid4().hex[:12]
    job = jobs[job_id] = {"status": "load", "done": 0, "total": 100, "error": None, "warnings": [],
                          "device": None, "file": out_audio, "seconds": 0}

    def run():
        t0 = time.time()
        try:
            before = _model_mb()
            proc = subprocess.Popen([ws._python(), os.path.abspath(__file__), media, out_audio,
                                     "1" if keep_vocals else "0"],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=ws._NO_WINDOW)
            err = []
            threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True).start()
            state = {"phase": "load"}

            def watch_download():
                while proc.poll() is None and state["phase"] == "load":
                    grown = _model_mb() - before
                    if grown > 2:
                        job.update(status="download", done=min(99, int(grown * 100 / MODEL_MB)))
                    time.sleep(0.5)
            threading.Thread(target=watch_download, daemon=True).start()
            for raw in proc.stdout:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if msg.get("phase") == "load":
                    job["device"] = msg.get("device")
                elif msg.get("phase") == "run":
                    state["phase"] = "run"
                    job.update(status="running", total=max(int(msg["total"]), 1), done=0, device=msg.get("device"))
                elif "progress" in msg:
                    job["done"] = min(int(msg["progress"]), job["total"])
            proc.wait()
            state["phase"] = "end"
            if proc.returncode != 0:
                lines = b"".join(err).decode("utf-8", "replace").strip().splitlines()
                tail = next((l for l in reversed(lines) if "Error" in l), lines[-1] if lines else "")
                raise RuntimeError(tail or f"exit {proc.returncode}")
            job.update(done=job["total"], seconds=time.time() - t0, status="done")
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "No module named" in msg:
                msg = "មិនទាន់ដំឡើង Demucs"
            elif "4294967268" in msg or "No space left" in msg or "Errno 28" in msg:  # ffmpeg -28 = ENOSPC
                drive = os.path.splitdrive(tempfile.gettempdir())[0]
                msg = f"ដ្រាយ {drive} ពេញ — សូមលុបឯកសារខ្លះចេញពីដ្រាយ {drive} រួចធ្វើម្តងទៀត"
            job.update(status="error", error=f"លុបការនិយាយ: {msg}")

    threading.Thread(target=run, daemon=True).start()
    return job_id


def wait(job_id, on_tick=None, stop=None):
    """រង់ចាំ job ចប់ (សម្រាប់ thread ផ្សេង) → path ភ្លេង"""
    from srt_dub import jobs
    while True:
        job = jobs[job_id]
        if on_tick:
            on_tick(job)
        if job["status"] == "done":
            return job["file"]
        if job["status"] == "error":
            raise RuntimeError(job["error"])
        if stop is not None and stop.is_set():
            raise InterruptedError
        time.sleep(0.3)


if __name__ == "__main__":  # process កូន: vocal_remove.py <media> <out_audio> <keep_vocals 0|1>
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    _separate(sys.argv[1], sys.argv[2], sys.argv[3] == "1")
