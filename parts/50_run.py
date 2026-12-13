

def _icon():
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for name in (APP + ".png", os.path.join("packaging", APP + ".png")):
        path = os.path.join(here, name)
        if os.path.exists(path):
            return QtGui.QIcon(path)
    return QtGui.QIcon.fromTheme(APP)


def self_test(report):
    """The built app checks itself where it will run: every piece it carries answers, a sound is
    written and read back, the engine's process starts, the window opens. Leaves with 0 or 1."""
    lines, ok = [], True

    def check(name, fn):
        nonlocal ok
        try:
            lines.append(f"ok    {name}: {fn()}")
        except Exception as e:
            ok = False
            import traceback
            lines.append(f"FAIL  {name}: {type(e).__name__}: {e}\n{traceback.format_exc()}")

    work = os.path.join(DATA_DIR, "self-test")
    os.makedirs(work, exist_ok=True)

    def sound():
        rate = 48000
        t = np.arange(rate * 2) / rate
        tone = (np.sin(2 * np.pi * 440 * t) * 0.3 * 32767).astype("<i2")
        pcm = os.path.join(work, "tone.pcm")
        with open(pcm, "wb") as f:
            f.write(tone.tobytes())
        out = os.path.join(work, "tone.m4a")
        encode_m4a(pcm, rate, 1, out)
        ms = audio_length_ms(out)
        assert 1800 <= ms <= 2300, ms
        d = Decoder(out)
        d.seek(1.0)
        data, at = d.read()
        d.close()
        assert data and at is not None and at >= 0.9, at
        return f"AAC written and read back, {ms} ms"

    def pieces():
        import av
        import ctranslate2
        import faster_whisper
        import onnxruntime
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        get_speech_timestamps(np.zeros(16000, np.float32), VadOptions())        # the speech detector's own model is inside
        return f"faster-whisper {faster_whisper.__version__}, CTranslate2 {ctranslate2.__version__}, PyAV {av.__version__}, onnxruntime {onnxruntime.__version__}"

    def engine():
        job = os.path.join(work, "job.json")
        with open(job, "w", encoding="utf-8") as f:
            json.dump({"audio": os.path.join(work, "tone.m4a"), "model_dir": os.path.join(work, "no-model"), "out": os.path.join(work, "out.json")}, f)
        r = subprocess.run(engine_command() + ["--engine", job], capture_output=True, timeout=180, **quiet())
        with open(os.path.join(work, "out.json.progress"), encoding="utf-8") as f:
            said_ = f.read()
        assert '"error"' in said_ and r.returncode == 1, (r.returncode, said_[-300:], said(r.stderr)[-300:])
        return "the engine's process starts and answers (no model here: refused as it should)"

    def card():
        device, dirs = best_device({})
        return f"{nvidia_card() or 'no NVIDIA card'} → {device}"

    def store():
        s = Store(os.path.join(work, "recordings"))
        base = s.add(os.path.join(work, "tone.m4a"), title="a test", named=True)
        s.set_transcript(base, "Hello there.\n", {"language": "en", "segments": []})
        r = s.get(base)
        assert r and r.has_text and r.title == "a test" and r.duration > 1500, (r and r.title, r and r.duration)
        new, moves = s.rename(r, "another name")
        assert s.get(new).title == "another name" and len(moves) == 4, moves
        s.delete(s.get(new))
        assert not s.recordings()
        return "a recording is filed, renamed, deleted"

    def window():
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
        n = load_bundled_fonts()
        w = Main(Store(os.path.join(work, "recordings")))
        w.show()
        app.processEvents()
        mics = len(microphones())
        d = SettingsDialog(w)
        d.show()
        app.processEvents()
        d.close()
        w.quitting = True
        w.close()
        return f"the window and its settings open ({n} fonts, {mics} microphone(s), {_LANG})"

    for name, fn in (("pieces", pieces), ("sound", sound), ("engine", engine), ("graphics card", card), ("store", store), ("window", window)):
        check(name, fn)
    remove_tree(work)
    text = f"reader's recorder {VERSION} · {sys.platform} · self-test: {'all good' if ok else 'FAILED'}\n" + "\n".join(lines) + "\n"
    if report == "-":
        if sys.stdout:
            sys.stdout.write(text)
            sys.stdout.flush()
    else:
        with open(report, "w", encoding="utf-8") as f:
            f.write(text)
    os._exit(0 if ok else 1)


def unexpected(kind, error, trace):
    """An error nobody caught: written down, said in the status line — and the app goes on.
    (Left alone, PyQt ends the whole program on the spot, recording in hand.)"""
    import traceback
    words = "".join(traceback.format_exception(kind, error, trace))
    if sys.stderr:
        sys.stderr.write(words)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "errors.log"), "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} · {VERSION} · {sys.platform}\n{words}\n")
    except OSError:
        pass
    for w in QtWidgets.QApplication.topLevelWidgets() if QtWidgets.QApplication.instance() else ():
        if isinstance(w, Main):
            w.trouble = _("an error — see errors.log")
            QtCore.QTimer.singleShot(0, w.update_status)


SANS_FAMILY = "sans-serif"   # "Roboto" once the bundled font is loaded (load_bundled_fonts)


def bundled_fonts_dir():
    """Where the fonts shipped with the app lie: next to the script (packaging/fonts in the
    source tree, fonts/ once installed) or inside a PyInstaller bundle."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(getattr(sys, "_MEIPASS", ""), "fonts"), os.path.join(here, "fonts"), os.path.join(here, "packaging", "fonts")):
        if d and os.path.isdir(d):
            return d
    return None


def load_bundled_fonts():
    """Roboto Light and Regular travel with the app, so that every computer draws the same
    text instead of whatever sans-serif the system picks."""
    global SANS_FAMILY
    d = bundled_fonts_dir()
    if not d:
        return 0
    n = 0
    for name in sorted(os.listdir(d)):
        if name.lower().endswith((".ttf", ".otf")) and QtGui.QFontDatabase.addApplicationFont(os.path.join(d, name)) >= 0:
            n += 1
    if n:
        SANS_FAMILY = "Roboto"
    return n


def main():
    if "--engine" in sys.argv:                      # this program as its own engine: no window
        at = sys.argv.index("--engine")
        sys.exit(engine_main(sys.argv[at + 1]))
    sys.excepthook = unexpected
    threading.excepthook = lambda a: unexpected(a.exc_type, a.exc_value, a.exc_traceback)
    if "--self-test" in sys.argv:
        at = sys.argv.index("--self-test")
        self_test(sys.argv[at + 1] if len(sys.argv) > at + 1 else "-")
    credentials_cli(sys.argv)
    try:
        locale.setlocale(locale.LC_TIME, "")
    except locale.Error:
        pass
    # Sizes in the layout are pixels and text sizes are points: without this, a scaled screen
    # (125 %, 150 %, 200 %) grows the text and not the boxes around it.
    if hasattr(QtCore.Qt, "HighDpiScaleFactorRoundingPolicy"):
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    load_bundled_fonts()
    app.setApplicationName("reader's recorder")
    app.setDesktopFileName(APP)
    app.setWindowIcon(_icon())
    w = Main()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
