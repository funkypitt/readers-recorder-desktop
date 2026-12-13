

# ------------------------------------------------------------------------------------------
# Sound: PyAV (FFmpeg inside the wheel) reads every format and writes the AAC the phone writes
# ------------------------------------------------------------------------------------------

def audio_length_ms(path):
    try:
        import av
        with av.open(path) as c:
            if c.duration:
                return int(c.duration / 1000)
            s = c.streams.audio[0]
            if s.duration and s.time_base:
                return int(float(s.duration * s.time_base) * 1000)
            n = 0
            for frame in c.decode(audio=0):
                n += frame.samples / frame.sample_rate
            return int(n * 1000)
    except Exception:
        return 0


def encode_m4a(pcm_path, rate, channels, out, bitrate=128_000):
    """Raw 16-bit sound → AAC in an .m4a, one voice (mono), as the phone records."""
    import av
    tmp = out + ".part"
    with av.open(tmp, "w", format="ipod") as c:
        stream = c.add_stream("aac", rate=rate, layout="mono", options={"b": str(bitrate)})
        step = rate * channels * 2                     # a second at a time
        pts = 0
        with open(pcm_path, "rb") as f:
            while True:
                raw = f.read(step)
                if len(raw) < 2 * channels:
                    break
                a = np.frombuffer(raw[:len(raw) - len(raw) % (2 * channels)], dtype="<i2")
                if channels > 1:
                    a = a.reshape(-1, channels).astype(np.int32).mean(axis=1).astype(np.int16)
                frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(a.reshape(1, -1)), format="s16", layout="mono")
                frame.sample_rate = rate
                frame.pts = pts
                pts += frame.samples
                for packet in stream.encode(frame):
                    c.mux(packet)
        for packet in stream.encode(None):
            c.mux(packet)
    replace(tmp, out)


def decode_16k(path):
    """The whole file as Whisper wants it: one channel, 16 kHz, floats between −1 and 1."""
    import av
    out = []
    with av.open(path) as c:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in c.decode(audio=0):
            for g in resampler.resample(frame):
                out.append(g.to_ndarray().reshape(-1))
        for g in resampler.resample(None):
            out.append(g.to_ndarray().reshape(-1))
    if not out:
        return np.zeros(0, np.float32)
    return np.concatenate(out).astype(np.float32) / 32768.0


class Decoder:
    """A sound file as 16-bit stereo at 48 kHz, read a little at a time; can jump anywhere."""
    RATE, CHANNELS = 48000, 2

    def __init__(self, path):
        import av
        self.av = av
        self.c = av.open(path)
        self.stream = self.c.streams.audio[0]
        self.resampler = av.AudioResampler(format="s16", layout="stereo", rate=self.RATE)
        self.frames = self.c.decode(self.stream)
        self.skip_to = None             # seconds: frames before it are dropped after a jump
        self.ended = False

    def seek(self, seconds):
        seconds = max(0.0, seconds)
        try:
            self.c.seek(int(seconds * 1_000_000), backward=True)
        except Exception:
            self.c.seek(0)
        self.resampler = self.av.AudioResampler(format="s16", layout="stereo", rate=self.RATE)
        self.frames = self.c.decode(self.stream)
        self.skip_to, self.ended = seconds, False

    def read(self):
        """(bytes, seconds where they begin) — (b"", None) at the end."""
        while not self.ended:
            try:
                frame = next(self.frames)
            except StopIteration:
                self.ended = True
                break
            except Exception:
                continue
            at = float(frame.pts * frame.time_base) if frame.pts is not None and frame.time_base else None
            if self.skip_to is not None and at is not None:
                if at + frame.samples / frame.sample_rate <= self.skip_to:
                    continue
                self.skip_to = None
            out = b"".join(bytes(g.planes[0])[:g.samples * 4] for g in self.resampler.resample(frame))
            if out:
                return out, at
        return b"", None

    def close(self):
        try:
            self.c.close()
        except Exception:
            pass


# ------------------------------------------------------------------------------------------
# The models. Two, both Whisper large-v3 as CTranslate2 reads it: the full one, careful — what
# this app is for — and the « turbo » one, a quarter of the decoder, for a computer that would
# take hours. Fetched when asked, never by themselves, into the app's folder; one already
# fetched by another program (Hugging Face's cache) is used where it is.
# ------------------------------------------------------------------------------------------

MODELS = {
    "large-v3": {"repo": "Systran/faster-whisper-large-v3", "bytes": 3_090_000_000},
    "large-v3-turbo": {"repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "bytes": 1_620_000_000},
}
MODEL_FILES = ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "model.bin")
DEFAULT_MODEL = "large-v3"
HUB = os.environ.get("READERS_RECORDER_HUB", "https://huggingface.co")


def models_dir():
    return os.path.join(DATA_DIR, "models")


def model_label(key):
    return {"large-v3": _("careful"), "large-v3-turbo": _("quicker")}.get(key, key)


def size_label(n):
    """3.1 GB here; 3,1 Go in French, 3,1 GB where the comma is the decimal sign."""
    giga, mega = ("Go", "Mo") if _LANG == "fr" else ("ГБ", "МБ") if _LANG == "ru" else ("GB", "MB")
    if n >= 1e9:
        return f"{n / 1e9:.1f}".replace(".", "," if _LANG in ("fr", "de", "es", "pt", "ru") else ".") + " " + giga
    return f"{n / 1e6:.0f} {mega}"


def _complete(folder):
    if os.path.isfile(os.path.join(folder, "canned.json")):
        return True
    return os.path.isfile(os.path.join(folder, "model.bin")) and os.path.isfile(os.path.join(folder, "config.json")) \
        and os.path.isfile(os.path.join(folder, "tokenizer.json")) and not os.path.exists(os.path.join(folder, "model.bin.part"))


def find_model(key):
    """(folder, ours) of an installed model, or (None, False). « ours » = in the app's folder, so
    it can be deleted from here."""
    own = os.path.join(models_dir(), key)
    if os.path.isfile(os.path.join(own, ".complete")) and _complete(own):
        return own, True
    repo = MODELS.get(key, {}).get("repo", "")
    hub = os.environ.get("HF_HUB_CACHE") or os.path.join(os.environ.get("HF_HOME") or os.path.expanduser("~/.cache/huggingface"), "hub")
    snaps = os.path.join(hub, "models--" + repo.replace("/", "--"), "snapshots")
    try:
        for s in sorted(os.listdir(snaps)):
            if _complete(os.path.join(snaps, s)):
                return os.path.join(snaps, s), False
    except OSError:
        pass
    return None, False


def model_bytes(folder):
    total = 0
    for root, _d, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def fetch_file(url, out, progress=None, stop=None):
    """One file by HTTP, carried on from where a « .part » left off."""
    part = out + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"User-Agent": f"{APP}-desktop/{VERSION}"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with requests.get(url, stream=True, timeout=(30, 120), headers=headers, allow_redirects=True) as r:
        if r.status_code == 416:                        # the part is already the whole file
            replace(part, out)
            return
        if r.status_code not in (200, 206):
            raise OSError(f"HTTP {r.status_code}")
        if r.status_code == 200:
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        with open(part, "ab" if have else "wb") as f:
            for chunk in r.iter_content(1024 * 1024):
                if stop and stop():
                    raise InterruptedError()
                f.write(chunk)
                have += len(chunk)
                if progress:
                    progress(have, total)
    replace(part, out)


def fetch_model(key, progress=None, stop=None):
    """The model's files into the app's folder; `progress(done, total)` in bytes."""
    folder = os.path.join(models_dir(), key)
    os.makedirs(folder, exist_ok=True)
    whole = MODELS[key]["bytes"]
    done = 0
    for name in MODEL_FILES:
        out = os.path.join(folder, name)
        if not os.path.exists(out):
            try:
                fetch_file(f"{HUB}/{MODELS[key]['repo']}/resolve/main/{name}", out,
                           (lambda d, t, base=done: progress(base + d, max(whole, base + t))) if progress else None, stop)
            except OSError as e:
                if name == "vocabulary.json" and "404" in str(e):      # some conversions keep it in the tokenizer
                    continue
                raise
        done += os.path.getsize(out)
    with open(os.path.join(folder, ".complete"), "w") as f:
        f.write(VERSION)
    return folder


def delete_model(key):
    remove_tree(os.path.join(models_dir(), key))


# ------------------------------------------------------------------------------------------
# The graphics card. CTranslate2 writes down ten to thirty times faster on an NVIDIA card, when
# it finds two libraries (cuBLAS 12 and cuDNN 9). They are looked for where programs usually
# leave them; when they are nowhere, the settings offer to fetch them (NVIDIA's own packages on
# pypi.org) into the app's folder. Macs and other cards: the processor.
# ------------------------------------------------------------------------------------------

GPU_PACKAGES = ("nvidia-cublas-cu12", "nvidia-cudnn-cu12")
_GPU_NEEDS = ("cublas64_12.dll", "cudnn64_9.dll") if sys.platform == "win32" else ("libcublas.so.12", "libcudnn.so.9")


def gpu_dir():
    return os.path.join(DATA_DIR, "gpu")


def nvidia_card():
    """The NVIDIA card's name, or None. Asked once."""
    if not hasattr(nvidia_card, "name"):
        nvidia_card.name = None
        if sys.platform != "darwin":
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                                     text=True, timeout=10, **quiet())
                if out.returncode == 0 and out.stdout.strip():
                    nvidia_card.name = out.stdout.strip().splitlines()[0].strip()
            except (OSError, subprocess.SubprocessError):
                pass
    return nvidia_card.name


def gpu_library_dirs():
    """The folders that hold the two libraries, or None when one of them is nowhere. [] = the
    system finds them by itself."""
    def holding(roots):
        found = {}
        for root in roots:
            for sub, _d, files in os.walk(root):
                for need in _GPU_NEEDS:
                    if need in files and need not in found:
                        found[need] = sub
        return found
    own = holding([gpu_dir()]) if os.path.isdir(gpu_dir()) else {}
    if len(own) == len(_GPU_NEEDS):
        return sorted(set(own.values()))
    if sys.platform.startswith("linux"):
        try:
            known = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=10).stdout
            if all(n in known for n in _GPU_NEEDS):
                return []
        except (OSError, subprocess.SubprocessError):
            pass
    import glob
    roots = []
    for pattern in ("~/.local/lib/python3*/site-packages/nvidia", "/usr/lib/python3*/site-packages/nvidia",
                    "/usr/local/lib/python3*/dist-packages/nvidia", "~/AppData/Roaming/Python/Python3*/site-packages/nvidia",
                    "~/AppData/Local/Programs/Python/Python3*/Lib/site-packages/nvidia"):
        roots += sorted(glob.glob(os.path.expanduser(pattern)), reverse=True)
    for root in roots:
        got = holding([root])
        if len(got) == len(_GPU_NEEDS):
            return sorted(set(got.values()))
    return None


def fetch_gpu_libraries(progress=None, stop=None):
    """NVIDIA's cuBLAS and cuDNN wheels from pypi.org; only the libraries are kept."""
    import zipfile
    tag = "win_amd64" if sys.platform == "win32" else "manylinux"
    arch = "" if sys.platform == "win32" else "x86_64"
    wheels = []
    for name in GPU_PACKAGES:
        r = requests.get(f"https://pypi.org/pypi/{name}/json", timeout=(30, 60))
        r.raise_for_status()
        info = r.json()
        versions = sorted(info["releases"], key=lambda v: [int(x) if x.isdigit() else 0 for x in re.split(r"[.+]", v)], reverse=True)
        if name == "nvidia-cudnn-cu12":
            versions = [v for v in versions if v.startswith("9.")]
        pick = None
        for v in versions:
            pick = next((f for f in info["releases"][v] if f["filename"].endswith(".whl") and tag in f["filename"] and arch in f["filename"]
                         and not f.get("yanked")), None)
            if pick:
                break
        if not pick:
            raise OSError(_("no library for this computer in %1", name))
        wheels.append(pick)
    whole = sum(w["size"] for w in wheels)
    os.makedirs(gpu_dir(), exist_ok=True)
    done = 0
    for w in wheels:
        out = os.path.join(gpu_dir(), w["filename"])
        fetch_file(w["url"], out, (lambda d, t, base=done: progress(base + d, whole)) if progress else None, stop)
        done += w["size"]
        with zipfile.ZipFile(out) as z:
            for member in z.namelist():
                low = member.lower()
                if (".so" in low or low.endswith(".dll")) and "/" in member:
                    target = os.path.join(gpu_dir(), os.path.basename(member))
                    with z.open(member) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
        remove(out)
    return gpu_library_dirs()


def best_device(cfg=None):
    """("cuda", [folders]) when an NVIDIA card can be used, else ("cpu", [])."""
    if (cfg or {}).get("device") == "cpu" or not nvidia_card():
        return "cpu", []
    dirs = gpu_library_dirs()
    return ("cuda", dirs) if dirs is not None else ("cpu", [])


# ------------------------------------------------------------------------------------------
# Writing down — in a process of its own (this same program started with --engine): the window
# stays light, a stop is immediate, and the graphics card's memory is given back at the end.
#
# What makes the text good, in the order it matters:
#   · large-v3, the full model, read with a beam of five;
#   · the ORIGINAL recording, never a cleaned copy (a denoiser removes what Whisper leans on);
#   · the language found by listening to several passages where there is the most speech, not
#     to the first thirty seconds (a wrong language comes back as a fluent translation);
#   · only what a speech detector (Silero) hears is read, so silences and noise cannot be
#     « transcribed » into sentences nobody said;
#   · each passage read for itself, not primed with the text before it: one bad passage cannot
#     drag the following ones into repeating it (measured: see docs/NOTES.md);
#   · the names and rare words the settings give are told to Whisper before every passage.
# ------------------------------------------------------------------------------------------

WINDOW = 30 * 16000          # what Whisper looks at for one guess
PASSAGES, CANDIDATES, SPEECH = 3, 9, 0.4
SURE, UNLIKELY = 0.7, 0.1


def listen_language(model, wav, say):
    """(language, confidence, {language: probability}) over the passages with the most speech,
    or None when no speech was heard."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    total = len(wav)
    if total <= WINDOW:
        places = [0]
    else:
        n = max(1, min(CANDIDATES, total // WINDOW))
        places = sorted({(total - WINDOW) * (2 * i + 1) // (2 * n) for i in range(n)})
    shares = []
    for at in places:
        w = wav[at:at + WINDOW]
        try:
            spoken = sum(t["end"] - t["start"] for t in get_speech_timestamps(w, VadOptions()))
            shares.append((at, spoken / max(1, len(w))))
        except Exception as e:
            say({"note": f"no speech detector ({e})"})
            shares = [(at, 1.0) for at in places]
            break
    ranked = sorted(shares, key=lambda x: -x[1])
    spoken = [at for at, share in ranked if share >= SPEECH][:PASSAGES]
    chosen = sorted(spoken) or [at for at, share in ranked[:1] if share > 0.05]
    sums, used = {}, 0
    for at in chosen:
        _lang, _p, every = model.detect_language(audio=wav[at:at + WINDOW])
        for code, p in every or []:
            sums[code] = sums.get(code, 0.0) + p
        used += 1
    if not used or not sums:
        return None
    probs = {k: v / used for k, v in sums.items()}
    best = max(probs, key=probs.get)
    return best, probs[best], probs


def paragraphs(segments):
    """Timed lines → text, with the phone's rule: a break only where a sentence has ended, after
    a pause of 1.2 s once the paragraph has some body, or as soon as it passes about 600
    characters; a runaway sentence is cut at about 1,200."""
    out, cur, last_end = [], [], None
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        gap = (seg["start"] - last_end) if last_end is not None else 0
        body = " ".join(cur)
        ended = bool(re.search(r"[.!?…][\"'»”’)]*\s*$", body))
        if cur and ((ended and gap >= 1.2 and len(body) >= 250) or (ended and len(body) >= 600) or len(body) >= 1200):
            out.append(body)
            cur = []
        cur.append(text)
        last_end = seg["end"]
    if cur:
        out.append(" ".join(cur))
    return "\n\n".join(out) + "\n" if out else ""


def engine_main(job_file):
    """The engine's process. Reads a job (JSON), says where it is in the job's « progress » file,
    one JSON object per line (a file, not its standard output: a windowed program has none on
    Windows), and leaves the result in the job's « out » file."""
    with open(job_file, encoding="utf-8") as f:
        job = json.load(f)
    progress = open(job["out"] + ".progress", "a", encoding="utf-8")

    def say(obj):
        progress.write(json.dumps(obj, ensure_ascii=False) + "\n")
        progress.flush()

    for d in job.get("library_dirs") or []:
        if sys.platform == "win32" and os.path.isdir(d):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    try:
        canned = os.path.join(job.get("model_dir") or "", "canned.json")
        if os.path.exists(canned):                  # the tests' stand-in for a 3 GB model
            with open(canned, encoding="utf-8") as f:
                out = json.load(f)
            say({"device": "cpu"})
            for i in range(1, 5):
                time.sleep(float(out.get("pace", 0.05)))
                say({"at": i * 25, "of": 100})
            with open(job["out"], "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False)
            say({"done": True})
            return 0
        from faster_whisper import WhisperModel
        device = job.get("device") or "cpu"
        model = None
        if device == "cuda":
            try:
                model = WhisperModel(job["model_dir"], device="cuda", compute_type="float16")
                model.detect_language(audio=np.zeros(16000, np.float32))        # the libraries are only loaded at the first use
            except Exception as e:
                say({"note": "gpu", "why": f"{type(e).__name__}: {e}"[:300]})
                model, device = None, "cpu"
        if model is None:
            threads = int(job.get("threads") or 0) or max(1, min(16, (os.cpu_count() or 4) - 1))
            model = WhisperModel(job["model_dir"], device="cpu", compute_type="int8", cpu_threads=threads)
        say({"device": device})
        wav = decode_16k(job["audio"])
        total = len(wav) / 16000
        language, heard, overruled = (job.get("language") or "").strip() or None, False, ""
        try:
            found = listen_language(model, wav, say) if total > 0.5 else None
        except Exception as e:
            say({"note": f"language not found by listening: {e}"})
            found = None
        if found:
            best, conf, probs = found
            if not language:
                language, heard = best, True
            elif best != language and conf >= SURE and probs.get(language, 0.0) < UNLIKELY and not job.get("language_sure"):
                overruled, language, heard = language, best, True
            else:
                heard = best == language
        say({"language": language or "", "heard": heard})
        segments = []
        if found or language:
            words = (job.get("words") or "").strip()
            # the settings measured in docs/NOTES.md: a beam of five, only what the speech detector
            # hears, each passage read for itself
            result, info = model.transcribe(wav, language=language, beam_size=5, best_of=5, vad_filter=True,
                                            condition_on_previous_text=False, hotwords=words or None)
            language = language or info.language
            for seg in result:
                text = seg.text.strip()
                if text:
                    segments.append({"start": round(seg.start, 2), "end": round(seg.end, 2), "text": text})
                say({"at": round(seg.end, 1), "of": round(total, 1)})
        out = {"language": language or "", "heard": heard, "segments": segments, "device": device,
               "seconds": round(total, 1)}
        if overruled:
            out["language_setting"] = overruled
        with open(job["out"] + ".part", "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        os.replace(job["out"] + ".part", job["out"])
        say({"done": True})
        return 0
    except Exception as e:
        import traceback
        say({"error": f"{type(e).__name__}: {e}"[:400], "trace": traceback.format_exc()[-2000:]})
        return 1
    finally:
        progress.close()


def engine_command():
    """How this program starts itself as the engine."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def engine_environment(dirs):
    """The environment the engine starts in: the graphics card's libraries where it will look."""
    env = QtCore.QProcessEnvironment.systemEnvironment()
    if dirs and sys.platform != "win32":
        var = "LD_LIBRARY_PATH"
        env.insert(var, os.pathsep.join(list(dirs) + ([env.value(var)] if env.value(var) else [])))
    env.insert("PYTHONUTF8", "1")
    env.insert("PYTHONIOENCODING", "utf-8")
    return env


def words_of_mistake(text):
    """What a model's failure means, for the status line."""
    low = text.lower()
    if "out of memory" in low:
        return _("not enough memory for this model")
    if "no such file" in low or "invalid data" in low:
        return _("this file could not be read as sound")
    return text.split("\n")[0][:140]
