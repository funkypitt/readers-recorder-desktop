

# ------------------------------------------------------------------------------------------
# UI pieces
# ------------------------------------------------------------------------------------------

class Job(QtCore.QObject):
    """Runs one job off the UI thread; `note` carries what it says on the way."""
    done = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)
    note = QtCore.pyqtSignal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(self.note.emit))
        except Exception as e:
            self.failed.emit(str(e))


def clear(layout):
    """Empties a layout: its widgets disappear at once and are deleted at the next idle moment.
    They keep their parent until then: without one, a widget belongs to Python, which destroys
    it as soon as nothing names it — in the middle of its own click, when the click is what
    empties the layout (a crash on Windows)."""
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.hide()
            w.deleteLater()


def elide(label, text):
    """The text on one line of the label's width, « … » in the middle of what does not fit."""
    label.setToolTip(text)
    label.setText(label.fontMetrics().elidedText(text, QtCore.Qt.ElideRight, max(40, label.width())))


class Clickable(QtWidgets.QLabel):
    clicked = QtCore.pyqtSignal()

    def __init__(self, text="", name=None):
        super().__init__(text)
        if name:
            self.setObjectName(name)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()


def rule(vertical=False):
    r = QtWidgets.QFrame()
    r.setObjectName("sep")
    r.setFixedWidth(1) if vertical else r.setFixedHeight(1)
    return r


def scrolling_page(window):
    """The widget a window's content is laid on. It scrolls when the screen is too small for it."""
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    page = QtWidgets.QWidget()
    area.setWidget(page)
    box = QtWidgets.QVBoxLayout(window)
    box.setContentsMargins(0, 0, 0, 0)
    box.addWidget(area)
    return page


class Fit(QtCore.QObject):
    """A window as tall as its content asks for at its width, now and when a message comes.
    Left to itself Qt counts a wrapped text for fewer lines than it takes, and a height given
    in pixels squeezes the fields once the text is larger or longer than the day it was chosen.
    The width is in characters, so it follows the text size; the screen is the limit."""

    def __init__(self, window, chars, page=None):
        super().__init__(window)
        self.window, self.chars, self.page = window, chars, page or window
        window.installEventFilter(self)
        self.page.installEventFilter(self)
        self.fit()

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.window and kind == QtCore.QEvent.Show:
            self.fit()
        elif obj is self.page and kind == QtCore.QEvent.LayoutRequest and self.window.isVisible():
            self.fit()          # a text changed: Qt has refreshed the layout's sizes before telling
        return False

    def fit(self):
        w, lay = self.window, self.page.layout()
        w.ensurePolished()
        for child in w.findChildren(QtWidgets.QWidget):
            child.ensurePolished()      # the sizes of the style sheet, known before the first show
        shown = w.isVisible()
        if not shown:
            lay.invalidate()    # sizes cached before the style sheet was applied. Qt answers with a
            # LayoutRequest once the window is shown; fitting again on it would invalidate again,
            # and the window would fit itself without end (the main thread spinning, and on GNOME
            # Wayland the GTK file dialog never getting its turn to draw: an invisible window).
        screen = QtWidgets.QApplication.screenAt(w.geometry().center()) if shown else None
        room = (screen or QtWidgets.QApplication.primaryScreen()).availableGeometry().size() - QtCore.QSize(40, 80)
        width = max(self.chars * w.fontMetrics().averageCharWidth(), lay.totalMinimumSize().width(), w.width() if shown else 0)
        need = lay.totalHeightForWidth(width) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        height = min(need, max(room.height(), 240))
        area = w.findChild(QtWidgets.QScrollArea)
        if need > height and area and not shown:
            width += area.verticalScrollBar().sizeHint().width()      # the page keeps its width beside the scroll bar
        width = min(width, max(room.width(), 320))
        if not shown:
            w.setMinimumSize(width, height)
            w.resize(width, height)
        elif height > w.height():
            w.setMinimumHeight(height)
            w.resize(w.width(), height)




SUB = QtCore.Qt.UserRole + 1


class RowDelegate(QtWidgets.QStyledItemDelegate):
    """The list: a recording's title, then a dim line (when, how long, where it stands). The
    chosen row is filled with the theme's accent, like every selection in the Reader's apps.
    With a colour theme every row is a rounded card (tile, press under the mouse); in the two
    inks the rows are text on the page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fg, self.bg = QtGui.QColor("#000"), QtGui.QColor("#fff")
        self.accent, self.on_accent = self.fg, self.bg
        self.tile, self.press, self.tiles = self.bg, self.bg, False
        self.big, self.small = QtGui.QFont(), QtGui.QFont()

    def sizeHint(self, option, index):
        fb, fs = QtGui.QFontMetrics(self.big), QtGui.QFontMetrics(self.small)
        if index.data(QtCore.Qt.UserRole) is None:
            return QtCore.QSize(100, fs.height() * 4 + 24)
        return QtCore.QSize(100, fb.height() + fs.height() + 22 + (6 if self.tiles else 0))

    def paint(self, p, option, index):
        p.save()
        real = index.data(QtCore.Qt.UserRole) is not None
        sel = bool(option.state & QtWidgets.QStyle.State_Selected) and real
        fg = self.on_accent if sel else self.fg
        if self.tiles and real:
            p.fillRect(option.rect, self.bg)
            hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(self.accent if sel else self.press if hover else self.tile)
            p.drawRoundedRect(QtCore.QRectF(option.rect.adjusted(8, 3, -8, -3)), 12, 12)
            r = option.rect.adjusted(22, 13, -22, -13)
        else:
            p.fillRect(option.rect, self.accent if sel else self.bg)
            r = option.rect.adjusted(22, 10, -22, -10)
        dim = QtGui.QColor(fg)
        dim.setAlphaF(0.6 if sel else 0.55)
        fb, fs = QtGui.QFontMetrics(self.big), QtGui.QFontMetrics(self.small)
        if not real:                                        # the empty-list message
            p.setFont(self.small)
            p.setPen(dim)
            p.drawText(r, QtCore.Qt.TextWordWrap | QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, index.data(QtCore.Qt.DisplayRole))
        else:
            p.setFont(self.big)
            p.setPen(fg)
            p.drawText(QtCore.QRect(r.left(), r.top(), r.width(), fb.height()), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       fb.elidedText(index.data(QtCore.Qt.DisplayRole), QtCore.Qt.ElideRight, r.width()))
            p.setFont(self.small)
            p.setPen(dim)
            p.drawText(QtCore.QRect(r.left(), r.top() + fb.height(), r.width(), fs.height()), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       fs.elidedText(index.data(SUB) or "", QtCore.Qt.ElideRight, r.width()))
        p.restore()


class Line(QtWidgets.QWidget):
    """A thin rule, filled from the left up to a share of its width: where the playing is (a
    click or a drag moves it there), how loud the microphone hears, how far a job has come."""
    moved = QtCore.pyqtSignal(float)

    def __init__(self, seekable=False):
        super().__init__()
        self.share, self.seekable = 0.0, seekable
        self.fg, self.rl = QtGui.QColor("#000"), QtGui.QColor(0, 0, 0, 60)
        self.setFixedHeight(28 if seekable else 12)
        if seekable:
            self.setCursor(QtCore.Qt.PointingHandCursor)

    def set(self, share):
        share = min(1.0, max(0.0, share))
        if abs(share - self.share) > 0.0005:
            self.share = share
            self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        y, w = self.height() // 2, self.width()
        p.fillRect(0, y, w, 1, self.rl)
        p.fillRect(0, y - 1, int(w * self.share), 3, self.fg)
        if self.seekable:
            p.fillRect(max(0, int(w * self.share) - 1), y - 7, 3, 15, self.fg)

    def _at(self, e):
        self.moved.emit(min(1.0, max(0.0, e.x() / max(1, self.width()))))

    def mousePressEvent(self, e):
        if self.seekable and e.button() == QtCore.Qt.LeftButton:
            self._at(e)

    def mouseMoveEvent(self, e):
        if self.seekable and e.buttons() & QtCore.Qt.LeftButton:
            self._at(e)


# ------------------------------------------------------------------------------------------
# The microphone. The sound is written as it comes, raw, in the app's folder: whatever happens
# to the program, what was said is on the disk, and becomes a recording at the next start.
# ------------------------------------------------------------------------------------------

def session_dir():
    return os.path.join(DATA_DIR, "session")


def microphones():
    """[(the device's name, the name shown)…]. On Linux Qt lists every ALSA plug-in beside the real
    inputs: when the sound server's own inputs are there, only they are offered."""
    names = [d.deviceName() for d in QtMultimedia.QAudioDeviceInfo.availableDevices(QtMultimedia.QAudio.AudioInput)]
    served = [n for n in names if n.startswith("alsa_input.") or n.startswith("bluez_input.")]
    if served:
        names = served
    elif sys.platform.startswith("linux"):
        names = [n for n in names if n.startswith(("sysdefault:", "default", "pulse", "pipewire"))]
    out = []
    for n in names:
        label = n
        m = re.match(r"(?:alsa|bluez)_input\.(?:usb-|pci-)?(.+?)(?:-\d\d)?\.([\w-]+)$", n)
        if m:
            label = re.sub(r"^[0-9a-f]{4}_", "", m.group(1)).replace("_", " ").strip()
            label = re.sub(r"\s+[0-9A-F]{6,}$", "", label)
            if n.startswith("alsa_input.pci-"):
                label = _("built-in sound card")
        elif n.startswith("sysdefault:CARD="):
            label = n.split("=", 1)[1]
        out.append((n, label or n))
    return out


class Recorder(QtCore.QObject):
    level = QtCore.pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.input = self.device = self.file = None
        self.rate = self.channels = 0
        self.frames = 0
        self.created = 0
        self.paused = False
        self.pcm = ""

    @property
    def active(self):
        return self.input is not None

    def seconds(self):
        return self.frames / self.rate if self.rate else 0.0

    def pick(self, wanted):
        """The microphone asked for, else the system's; None when there is none."""
        info = next((d for d in QtMultimedia.QAudioDeviceInfo.availableDevices(QtMultimedia.QAudio.AudioInput)
                     if d.deviceName() == wanted), None) or QtMultimedia.QAudioDeviceInfo.defaultInputDevice()
        return None if info.isNull() else info

    def open_input(self, info, fmt):
        """(the input, the device its sound is read from)"""
        source = QtMultimedia.QAudioInput(info, fmt, self)
        device = source.start()
        if device is None or source.error() != QtMultimedia.QAudio.NoError:
            source.deleteLater()
            return None, None
        return source, device

    def start(self, wanted=""):
        info = self.pick(wanted)
        if info is None:
            raise OSError(_("no microphone found"))
        fmt = QtMultimedia.QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(1)
        fmt.setSampleSize(16)
        fmt.setCodec("audio/pcm")
        fmt.setByteOrder(QtMultimedia.QAudioFormat.LittleEndian)
        fmt.setSampleType(QtMultimedia.QAudioFormat.SignedInt)
        if not info.isFormatSupported(fmt):
            fmt = info.nearestFormat(fmt)
            if fmt.sampleSize() != 16 or fmt.sampleType() != QtMultimedia.QAudioFormat.SignedInt or fmt.sampleRate() <= 0:
                raise OSError(_("this microphone gives a sound the app cannot take"))
        source, device = self.open_input(info, fmt)
        if source is None:
            raise OSError(_("the microphone could not be opened"))
        self.rate, self.channels = fmt.sampleRate(), max(1, fmt.channelCount())
        os.makedirs(session_dir(), exist_ok=True)
        self.created = now_ms()
        self.pcm = os.path.join(session_dir(), f"{self.created}.pcm")
        with open(self.pcm + ".json", "w", encoding="utf-8") as f:
            json.dump({"rate": self.rate, "channels": self.channels, "created": self.created}, f)
        self.file = open(self.pcm, "wb")
        self.frames, self.paused = 0, False
        self.input, self.device = source, device
        self.device.readyRead.connect(self.take)

    def take(self):
        if not self.device:
            return
        raw = bytes(self.device.readAll())
        if not raw or self.paused:
            return
        self.file.write(raw)
        a = np.frombuffer(raw[:len(raw) - len(raw) % 2], dtype="<i2")
        self.frames += len(a) // self.channels
        if len(a):
            rms = float(np.sqrt(np.mean((a.astype(np.float32) / 32768) ** 2)))
            # −60 dB … 0 dB across the line: a quiet room shows a little, a voice about two thirds
            self.level.emit(max(0.0, min(1.0, 1 + (20 * np.log10(max(rms, 1e-6))) / 60)))

    def pause(self, on):
        self.paused = on
        if on:
            self.level.emit(0.0)

    def stop(self):
        """Ends the recording; returns (raw file, rate, channels, created, seconds)."""
        if self.input:
            self.take()
            self.input.stop()
            self.input.deleteLater()
        self.input = self.device = None
        if self.file:
            self.file.flush()
            self.file.close()
            self.file = None
        return self.pcm, self.rate, self.channels, self.created, self.seconds()


def raw_to_recording(store, pcm, rate, channels, created):
    """A raw session file becomes <base>.m4a in the folder; the raw file goes. Returns the base,
    or None when there was less than half a second."""
    size = os.path.getsize(pcm) if os.path.exists(pcm) else 0
    seconds = size / (2 * channels * rate) if rate else 0
    base = None
    if seconds >= 0.5:
        out = os.path.join(session_dir(), f"{created}.m4a")
        encode_m4a(pcm, rate, channels, out)
        base = store.add(out, created=created, keep=False, duration=int(seconds * 1000))
    for p in (pcm, pcm + ".json"):
        try:
            remove(p)
        except OSError:
            pass
    return base


def recover_sessions(store):
    """Recordings a crash or a power cut left raw: each becomes a recording. Returns how many."""
    n = 0
    try:
        names = sorted(os.listdir(session_dir()))
    except OSError:
        return 0
    for name in names:
        p = os.path.join(session_dir(), name)
        if name.endswith(".pcm"):
            try:
                with open(p + ".json", encoding="utf-8") as f:
                    d = json.load(f)
                if raw_to_recording(store, p, int(d["rate"]), int(d["channels"]), int(d["created"])):
                    n += 1
            except Exception:
                pass
        elif name.endswith((".m4a", ".part")):
            try:
                remove(p)
            except OSError:
                pass
    return n


# ------------------------------------------------------------------------------------------
# Listening: the file is decoded here and handed to the sound card, the same way on every system
# ------------------------------------------------------------------------------------------

class Player(QtCore.QObject):
    moved = QtCore.pyqtSignal()        # the position or the state changed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.decoder = self.output = self.sink = None
        self.path, self.playing, self.position, self.length = "", False, 0.0, 0.0
        self.pending = b""
        self.pending_at = None
        self.timer = QtCore.QTimer(self, interval=25, timeout=self.feed)

    def load(self, path, length_seconds):
        self.close()
        self.path, self.length, self.position = path, length_seconds, 0.0
        self.moved.emit()

    def _open(self):
        if self.decoder is None:
            self.decoder = Decoder(self.path)
            if self.position > 0:
                self.decoder.seek(self.position)
        if self.output is None:
            fmt = QtMultimedia.QAudioFormat()
            fmt.setSampleRate(Decoder.RATE)
            fmt.setChannelCount(Decoder.CHANNELS)
            fmt.setSampleSize(16)
            fmt.setCodec("audio/pcm")
            fmt.setByteOrder(QtMultimedia.QAudioFormat.LittleEndian)
            fmt.setSampleType(QtMultimedia.QAudioFormat.SignedInt)
            dev = QtMultimedia.QAudioDeviceInfo.defaultOutputDevice()
            if dev.isNull():
                raise RuntimeError("no audio output device")
            self.output = QtMultimedia.QAudioOutput(dev, fmt, self)
            self.output.setBufferSize(Decoder.RATE * 4 // 5)        # a fifth of a second
            self.sink = self.output.start()
            if self.sink is None:
                raise RuntimeError("audio output could not start")

    def play(self):
        if not self.path:
            return
        if self.length and self.position >= self.length - 0.05:
            self.position = 0.0
            if self.decoder:
                self.decoder.seek(0)
        try:
            self._open()
        except Exception:
            self.close()
            raise
        if self.output.state() == QtMultimedia.QAudio.SuspendedState:
            self.output.resume()
        self.playing = True
        self.timer.start()
        self.moved.emit()

    def pause(self):
        self.playing = False
        self.timer.stop()
        if self.output:
            self.output.suspend()
        self.moved.emit()

    def toggle(self):
        self.pause() if self.playing else self.play()

    def seek(self, seconds):
        seconds = max(0.0, min(seconds, self.length or seconds))
        self.position = seconds
        self.pending, self.pending_at = b"", None
        if self.decoder:
            self.decoder.seek(seconds)
        if self.output:
            self.output.reset()                 # what was waiting in the sound card is dropped
            self.sink = self.output.start()
            if not self.playing:
                self.output.suspend()
        self.moved.emit()

    def feed(self):
        if not (self.playing and self.output and self.sink):
            return
        free = self.output.bytesFree()
        while free > 0:
            if not self.pending:
                self.pending, self.pending_at = self.decoder.read()
                if not self.pending:
                    if self.decoder.ended:
                        self.finish()
                    return
                if self.pending_at is not None:
                    waiting = (self.output.bufferSize() - free) / (Decoder.RATE * 4)
                    self.position = max(0.0, self.pending_at - waiting)
            n = self.sink.write(self.pending[:free - free % 4])
            if n <= 0:
                break
            self.pending = self.pending[n:]
            free -= n
            self.position += n / (Decoder.RATE * 4) if self.pending_at is None else 0
        self.moved.emit()

    def finish(self):
        self.playing = False
        self.timer.stop()
        self.position = self.length
        if self.decoder:
            self.decoder.close()
            self.decoder = None
        self.moved.emit()

    def close(self):
        self.timer.stop()
        self.playing = False
        if self.output:
            self.output.stop()
            self.output.deleteLater()
        if self.decoder:
            self.decoder.close()
        self.decoder = self.output = self.sink = None
        self.pending = b""


# ------------------------------------------------------------------------------------------
# The queue of recordings to write down: one at a time, each in the engine's own process
# ------------------------------------------------------------------------------------------

class Transcriber(QtCore.QObject):
    changed = QtCore.pyqtSignal()               # the queue or the progress moved
    done = QtCore.pyqtSignal(str, object)       # base, the engine's result
    failed = QtCore.pyqtSignal(str, str)        # base, why

    def __init__(self, parent=None):
        super().__init__(parent)
        self.queue = []                 # jobs waiting: dicts with "base"
        self.job = None                 # the one being written down
        self.process = None
        self.share = 0.0
        self.device = ""
        self.gpu_refused = ""           # why the graphics card was not used, the last time
        self.seen = 0
        self.error = ""
        self.poll = QtCore.QTimer(self, interval=300, timeout=self.read)

    def waiting(self, base):
        return any(j["base"] == base for j in self.queue)

    def working(self, base):
        return bool(self.job and self.job["base"] == base)

    def busy(self):
        return bool(self.job or self.queue)

    def add(self, job):
        if self.waiting(job["base"]) or self.working(job["base"]):
            return
        self.queue.append(job)
        self.changed.emit()
        self.next()

    def cancel(self, base):
        self.queue = [j for j in self.queue if j["base"] != base]
        if self.working(base) and self.process:
            self.job["cancelled"] = True
            self.process.kill()
        self.changed.emit()

    def cancel_all(self):
        self.queue = []
        if self.process:
            self.job["cancelled"] = True
            self.process.kill()
            self.process.waitForFinished(3000)

    def next(self):
        if self.job or not self.queue:
            return
        self.job = self.queue.pop(0)
        self.share, self.error = 0.0, ""
        work = os.path.join(DATA_DIR, "work")
        os.makedirs(work, exist_ok=True)
        self.job["out"] = os.path.join(work, uuid.uuid4().hex + ".json")
        job_file = self.job["out"] + ".job"
        with open(job_file, "w", encoding="utf-8") as f:
            json.dump({k: self.job[k] for k in ("audio", "model_dir", "language", "language_sure", "words", "device",
                                                "library_dirs", "threads", "out") if k in self.job}, f, ensure_ascii=False)
        self.job["job_file"] = job_file
        self.seen = 0
        p = self.process = QtCore.QProcess(self)
        p.setProcessEnvironment(engine_environment(self.job.get("library_dirs") or []))
        p.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        p.finished.connect(self.finished)
        p.errorOccurred.connect(self.broke)
        cmd = engine_command() + ["--engine", job_file]
        p.start(cmd[0], cmd[1:])
        self.poll.start()
        self.changed.emit()

    def read(self):
        """What the engine has said since the last look, from its progress file."""
        if not self.job:
            return
        try:
            with open(self.job["out"] + ".progress", "rb") as f:
                f.seek(self.seen)
                data = f.read()
        except OSError:
            return
        end = data.rfind(b"\n") + 1
        if not end:
            return
        self.seen += end
        for line in data[:end].split(b"\n"):
            try:
                d = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if "at" in d and d.get("of"):
                self.share = min(1.0, d["at"] / d["of"])
            if "device" in d:
                self.device = d["device"]
            if d.get("note") == "gpu":
                self.gpu_refused = d.get("why", "")
            if "error" in d:
                self.error = d["error"]
        self.changed.emit()

    def broke(self, _error):
        if self.process and self.process.state() == QtCore.QProcess.NotRunning and self.job and not self.job.get("ended"):
            self.finished(-1, QtCore.QProcess.CrashExit)

    def finished(self, code, _status):
        job, self.job = self.job, None
        if not job or job.get("ended"):
            return
        job["ended"] = True
        self.poll.stop()
        self.job = job
        self.read()                     # its last words
        self.job = None
        stderr = said(bytes(self.process.readAll())) if self.process else ""
        self.process.deleteLater()
        self.process = None
        result = None
        if code == 0 and os.path.exists(job["out"]):
            try:
                with open(job["out"], encoding="utf-8") as f:
                    result = json.load(f)
            except (OSError, ValueError):
                pass
        for p in (job["out"], job["job_file"], job["out"] + ".progress"):
            try:
                remove(p)
            except OSError:
                pass
        if job.get("cancelled"):
            pass
        elif result is not None:
            self.done.emit(job["base"], result)
        else:
            self.failed.emit(job["base"], words_of_mistake(self.error or stderr.strip()[-400:] or _("the engine stopped")))
        self.changed.emit()
        QtCore.QTimer.singleShot(0, self.next)


class Fetch(QtCore.QObject):
    """Something long fetched off the UI thread (a model, the graphics card's libraries), with
    its progress and a way to stop it."""
    moved = QtCore.pyqtSignal()
    ended = QtCore.pyqtSignal(str)          # "" = done, else why not

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn, self.have, self.total, self.stopped, self.running = fn, 0, 0, False, False
        self.last = 0.0

    def start(self):
        self.running, self.stopped = True, False
        threading.Thread(target=self.run, daemon=True).start()

    def progress(self, have, total):
        self.have, self.total = have, total
        if time.time() - self.last > 0.3:
            self.last = time.time()
            self.moved.emit()

    def run(self):
        why = ""
        try:
            self.fn(self.progress, lambda: self.stopped)
        except InterruptedError:
            why = _("stopped")
        except requests.RequestException:
            why = _("cannot reach the server")
        except Exception as e:
            why = str(e) or type(e).__name__
        self.running = False
        self.ended.emit(why)

    def percent(self):
        return int(self.have * 100 / self.total) if self.total else 0


# ------------------------------------------------------------------------------------------
# Settings
# ------------------------------------------------------------------------------------------

SPOKEN = ("fr", "en", "de", "es", "pt", "ru", "it", "nl")       # offered first; the others follow in their own order


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main, cfg = main, main.cfg
        self.setWindowTitle("reader's recorder")
        page = scrolling_page(self)
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        def head(text):
            h = QtWidgets.QLabel(text)
            h.setObjectName("head")
            outer.addWidget(h)

        def hint(text, layout=None):
            h = QtWidgets.QLabel(text)
            h.setObjectName("dim")
            h.setWordWrap(True)
            (layout or outer).addWidget(h)
            return h

        def quiet_button(text, fn):
            b = QtWidgets.QPushButton(text)
            b.setObjectName("quiet")
            b.setAutoDefault(False)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(fn)
            return b

        # ---- writing down
        head(_("transcription"))
        self.model_rows = {}
        self.model_group = QtWidgets.QButtonGroup(self)
        for key in MODELS:
            row = QtWidgets.QHBoxLayout()
            radio = QtWidgets.QRadioButton(
                _("careful — Whisper large-v3, the most accurate (recommended)") if key == "large-v3"
                else _("quicker — large-v3 turbo, a little less accurate, about four times faster"))
            radio.setChecked(cfg.get("model", DEFAULT_MODEL) == key)
            self.model_group.addButton(radio)
            state = QtWidgets.QLabel("")
            state.setObjectName("dim")
            act = quiet_button("", lambda _c=False, k=key: self.model_action(k))
            row.addWidget(radio, 1)
            row.addWidget(state)
            row.addWidget(act)
            outer.addLayout(row)
            self.model_rows[key] = (radio, state, act)
        self.card = hint("")
        self.card_act = quiet_button("", self.card_action)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.card, 1)
        row.addWidget(self.card_act)
        outer.addLayout(row)

        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        self.language = QtWidgets.QComboBox()
        self.language.addItem(_("found by listening (recommended)"), "")
        for code in SPOKEN + tuple(c for c in LANGUAGE_NAMES if c not in SPOKEN):
            self.language.addItem(language_name(code), code)
        self.language.setCurrentIndex(max(0, self.language.findData(cfg.get("language", ""))))
        form.addRow(_("language spoken"), self.language)
        self.words = QtWidgets.QLineEdit(cfg.get("words", ""))
        self.words.setPlaceholderText(_("names and rare words, separated by commas"))
        form.addRow(_("words to spell right"), self.words)
        hint(_("People's names, places, technical words: told to Whisper before it listens, they come out spelt as you wrote them."))
        self.auto = QtWidgets.QCheckBox(_("transcribe by itself what is recorded or imported here"))
        self.auto.setChecked(bool(cfg.get("auto", True)))
        outer.addWidget(self.auto)
        self.auto_phone = QtWidgets.QCheckBox(_("and the recordings that arrive from the phone without their text"))
        self.auto_phone.setChecked(bool(cfg.get("auto_phone", False)))
        outer.addWidget(self.auto_phone)

        # ---- recording
        head(_("recording"))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        self.mic = QtWidgets.QComboBox()
        self.mic.addItem(_("the system's microphone"), "")
        for name, label in microphones():
            self.mic.addItem(label, name)
        self.mic.setCurrentIndex(max(0, self.mic.findData(cfg.get("microphone", ""))))
        form.addRow(_("microphone"), self.mic)

        # ---- the folders
        head(_("where the recordings are"))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        self.local = QtWidgets.QLineEdit(main.store.root)
        self.local.setCursorPosition(0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.local, 1)
        row.addWidget(quiet_button(_("choose…"), self.choose_local))
        form.addRow(_("folder on this computer"), row)
        hint(_("A cloud folder shares the recordings with your phone: the same server, folder and login as in Reader's Recorder on Android. kDrive: the number in the kDrive web address is enough as the server; your Infomaniak login, and an application password if two-factor authentication is on. Nextcloud and any WebDAV server work the same way. Empty: the recordings stay on this computer."))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        self.server = QtWidgets.QLineEdit(cfg.get("server", ""))
        self.server.setPlaceholderText("https://123456.connect.kdrive.infomaniak.com")
        self.user = QtWidgets.QLineEdit(cfg.get("username", ""))
        self.password = QtWidgets.QLineEdit(cfg.get("password", ""))
        self.password.setEchoMode(QtWidgets.QLineEdit.Password)
        self.folder = QtWidgets.QLineEdit(cfg.get("folder", "Recordings"))
        form.addRow(_("server"), self.server)
        form.addRow(_("username"), self.user)
        form.addRow(_("password"), self.password)
        form.addRow(_("folder on the server"), self.folder)
        creds = QtWidgets.QHBoxLayout()
        creds.addWidget(quiet_button(_("import credentials…"), lambda: self.credentials(False)))
        creds.addWidget(quiet_button(_("export credentials…"), lambda: self.credentials(True)))
        creds.addStretch(1)
        form.addRow("", creds)

        # ---- the look
        head(_("look"))
        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        self.theme = QtWidgets.QComboBox()
        for key in THEME_CYCLE:
            self.theme.addItem(_(THEME_LABELS[key]), key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(main.theme)))
        form.addRow(_("colours"), self.theme)
        self.size = QtWidgets.QSpinBox()
        self.size.setRange(9, 24)
        self.size.setValue(main.font_size)
        form.addRow(_("text size"), self.size)

        self.message = QtWidgets.QLabel("")
        self.message.setObjectName("dim")
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = QtWidgets.QPushButton(_("cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        ok = QtWidgets.QPushButton(_("save"))
        ok.setDefault(True)
        ok.clicked.connect(self.save)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        outer.addLayout(buttons)

        self.timer = QtCore.QTimer(self, interval=500, timeout=self.show_state)
        self.timer.start()
        self.show_state()
        Fit(self, 86, page)

    # ---- what is installed, what is being fetched
    def show_state(self):
        m = self.main
        for key, (_radio, state, act) in self.model_rows.items():
            folder, ours = find_model(key)
            fetch = m.fetches.get("model:" + key)
            if fetch and fetch.running:
                state.setText(_("fetching… %1 %", fetch.percent()))
                act.setText(_("stop"))
            elif folder:
                state.setText(_("installed · %1", size_label(model_bytes(folder))) if ours else _("installed (shared with other programs)"))
                act.setText(_("delete") if ours else "")
            else:
                state.setText(_("to fetch: %1", size_label(MODELS[key]["bytes"])))
                act.setText(_("fetch"))
            act.setVisible(bool(act.text()))
        card = nvidia_card()
        fetch = m.fetches.get("gpu")
        if sys.platform == "darwin":
            self.card.setText(_("On a Mac the processor transcribes: count about the recording's own length for the careful model on a recent Mac."))
            self.card_act.setText("")
        elif fetch and fetch.running:
            self.card.setText(_("graphics card: fetching what it needs… %1 %", fetch.percent()))
            self.card_act.setText(_("stop"))
        elif not card:
            self.card.setText(_("No NVIDIA graphics card here: the processor transcribes. Count about the recording's own length for the careful model, a quarter of it for the quicker one."))
            self.card_act.setText("")
        elif gpu_library_dirs() is None:
            self.card.setText(_("graphics card: %1 — it transcribes ten to thirty times faster, once two NVIDIA libraries are here (about 1.3 GB, fetched from pypi.org)", card))
            self.card_act.setText(_("fetch"))
        else:
            refused = m.transcriber.gpu_refused
            self.card.setText(_("graphics card: %1 — used for transcribing", card) if not refused
                              else _("graphics card: %1 — it refused the last time, the processor took over (%2)", card, refused[:120]))
            self.card_act.setText("")
        self.card_act.setVisible(bool(self.card_act.text()))

    def model_action(self, key):
        m = self.main
        fetch = m.fetches.get("model:" + key)
        if fetch and fetch.running:
            fetch.stopped = True
        elif find_model(key)[1]:
            delete_model(key)
        elif not find_model(key)[0]:
            m.fetch_model(key)
        self.show_state()

    def card_action(self):
        m = self.main
        fetch = m.fetches.get("gpu")
        if fetch and fetch.running:
            fetch.stopped = True
        else:
            m.fetch_gpu()
        self.show_state()

    def choose_local(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, _("folder on this computer"), self.local.text())
        if d:
            self.local.setText(d)

    def credentials(self, export):
        cfg = dict(self.main.cfg)
        cfg.update(server=normalize_server(self.server.text()), username=self.user.text().strip(),
                   password=self.password.text(), folder=self.folder.text().strip() or "Recordings")
        try:
            if export:
                path, _f = QtWidgets.QFileDialog.getSaveFileName(self, _("export credentials…"), os.path.join(os.path.expanduser("~"), "readers-credentials.json"), "JSON (*.json)",
                                                                 options=QtWidgets.QFileDialog.DontConfirmOverwrite)
                if path:
                    export_credentials(cfg, path)
                    self.message.setText(_("credentials exported to %1 — the file holds your passwords: keep it private", path))
            else:
                path, _f = QtWidgets.QFileDialog.getOpenFileName(self, _("import credentials…"), os.path.expanduser("~"), "JSON (*.json);;*")
                if path:
                    self.message.setText(import_credentials(cfg, path))
                    self.server.setText(cfg.get("server", ""))
                    self.user.setText(cfg.get("username", ""))
                    self.password.setText(cfg.get("password", ""))
                    self.folder.setText(cfg.get("folder", "Recordings"))
        except (OSError, ValueError) as e:
            self.message.setText(str(e))

    def save(self):
        cfg = self.main.cfg
        local = os.path.expanduser(self.local.text().strip())
        if local and local != self.main.store.root:
            try:
                os.makedirs(local, exist_ok=True)
            except OSError as e:
                self.message.setText(str(e))
                return
        server = normalize_server(self.server.text())
        if server and not self.user.text().strip():
            self.message.setText(_("the server needs a username"))
            return
        cfg.update(model=next(k for k, (radio, _s, _a) in self.model_rows.items() if radio.isChecked()),
                   language=self.language.currentData(), words=self.words.text().strip(), auto=self.auto.isChecked(),
                   auto_phone=self.auto_phone.isChecked(), microphone=self.mic.currentData(),
                   server=server, username=self.user.text().strip(), password=self.password.text(),
                   folder=self.folder.text().strip().strip("/") or "Recordings",
                   theme=self.theme.currentData(), font_size=self.size.value())
        if local:
            cfg["folder_here"] = local
        self.accept()
