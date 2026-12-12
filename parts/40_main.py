

SYNC_MINUTES = 5


class Main(QtWidgets.QMainWindow):
    store_changed = QtCore.pyqtSignal()
    sync_ended = QtCore.pyqtSignal(object)          # the sync's result, or the words of its failure
    said = QtCore.pyqtSignal(str)                   # a line for the status, from any thread
    saved = QtCore.pyqtSignal(object)               # a recording just put away: its base, or an error

    def __init__(self, store=None):
        super().__init__()
        self.cfg = load_config()
        self.cfg.setdefault("model", DEFAULT_MODEL)
        self.cfg.setdefault("language", "")
        self.cfg.setdefault("auto", True)
        self.store = store or Store(self.cfg.get("folder_here") or os.path.join(DATA_DIR, "recordings"))
        self.store.on_change = self.store_changed.emit          # from any thread: queued to the UI
        self.recorder = Recorder(self)
        self.player = Player(self)
        self.transcriber = Transcriber(self)
        self.fetches = {}             # "model:<key>" / "gpu" → Fetch
        self.wanted = []              # recordings to write down once the model is here: (base, language)
        self.current = None           # the recording on the right: its base
        self.rows = []                # what the list shows
        self.syncing = False
        self.sync_again = False
        self.sync_words = ""          # the last sync, in a few words
        self.sync_failed = False
        self.busy_elsewhere = set()   # bases another computer is writing down
        self.trouble = ""
        self.note = ""                # a passing line (« fetching… », « recovered… »)
        self.saving = False
        self.quitting = False
        self.setWindowTitle("reader's recorder")
        self.setAcceptDrops(True)
        self.resize(1180, 800)
        self.font_size = int(self.cfg.get("font_size", 13))
        self.theme = theme_of(self.cfg)

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        outer = QtWidgets.QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Left: find, the list, « record », the status line
        self.left = QtWidgets.QWidget()
        self.left.setFixedWidth(380)
        left = QtWidgets.QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        self.find = QtWidgets.QLineEdit()
        self.find.setObjectName("find")
        self.find.setPlaceholderText(_("find"))
        self.find.setToolTip(_("find in titles and in what was said") + " (Ctrl+F)")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self.refresh_list)
        left.addWidget(self.find)
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("rows")
        self.list.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.delegate = RowDelegate(self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.viewport().setAttribute(QtCore.Qt.WA_Hover, True)
        self.list.currentItemChanged.connect(self.list_moved)
        left.addWidget(self.list, 1)
        left.addWidget(rule())
        self.import_link = Clickable(_("bring in a sound file…"), "choice")
        self.import_link.setToolTip("Ctrl+O")
        self.import_link.clicked.connect(self.import_dialog)
        self.import_box = QtWidgets.QVBoxLayout()
        self.import_box.setContentsMargins(22, 10, 22, 10)
        self.import_box.addWidget(self.import_link)
        left.addLayout(self.import_box)
        self.record_button = Clickable("", "record")
        self.record_button.setToolTip("Ctrl+N")
        self.record_button.clicked.connect(self.record_or_stop)
        left.addWidget(self.record_button)
        bottom = QtWidgets.QHBoxLayout()
        bottom.setContentsMargins(22, 8, 16, 10)
        self.status = Clickable("", "dim")
        self.status.clicked.connect(self.status_clicked)
        bottom.addWidget(self.status, 1)
        self.gear = Clickable("⚙", "gear")
        self.gear.setToolTip(_("settings (Ctrl+,)"))
        self.gear.clicked.connect(self.setup)
        bottom.addWidget(self.gear, 0)
        left.addLayout(bottom)
        outer.addWidget(self.left)
        outer.addWidget(rule(vertical=True))

        # Right: a welcome, a recording, or the recording being made
        self.stack = QtWidgets.QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.welcome = QtWidgets.QWidget()
        wl = QtWidgets.QVBoxLayout(self.welcome)
        wl.setContentsMargins(60, 60, 60, 60)
        wl.addStretch(1)
        self.welcome_title = QtWidgets.QLabel("")
        self.welcome_title.setObjectName("big")
        self.welcome_title.setWordWrap(True)
        wl.addWidget(self.welcome_title)
        self.welcome_text = QtWidgets.QLabel("")
        self.welcome_text.setObjectName("dim")
        self.welcome_text.setWordWrap(True)
        wl.addWidget(self.welcome_text)
        wl.addStretch(2)
        self.stack.addWidget(self.welcome)

        self.view = QtWidgets.QWidget()
        dv = QtWidgets.QVBoxLayout(self.view)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(0)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(36, 12, 24, 4)
        # the recording's title is a field: a click in it, the title typed, Enter
        self.head = QtWidgets.QLineEdit()
        self.head.setObjectName("title")
        self.head.setPlaceholderText(_("give this recording a title"))
        self.head.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.head.returnPressed.connect(self.list.setFocus)
        self.head.editingFinished.connect(self.title_typed)
        head.addWidget(self.head, 1)
        dv.addLayout(head)
        self.info = QtWidgets.QLabel("")
        self.info.setObjectName("dim")
        self.info.setContentsMargins(36, 0, 24, 10)
        self.info.setWordWrap(True)
        dv.addWidget(self.info)
        play = QtWidgets.QHBoxLayout()
        play.setContentsMargins(36, 0, 36, 10)
        play.setSpacing(14)
        self.back = Clickable("−5 s", "action")
        self.back.clicked.connect(lambda: self.player.seek(self.player.position - 5))
        self.play = Clickable("▶", "play")
        self.play.setToolTip(_("play, pause (space)"))
        self.play.clicked.connect(self.toggle_play)
        self.ahead = Clickable("+10 s", "action")
        self.ahead.clicked.connect(lambda: self.player.seek(self.player.position + 10))
        self.where = Line(seekable=True)
        self.where.moved.connect(lambda share: self.player.seek(share * self.player.length))
        self.clock = QtWidgets.QLabel("")
        self.clock.setObjectName("dim")
        for w in (self.back, self.play, self.ahead):
            play.addWidget(w)
        play.addWidget(self.where, 1)
        play.addWidget(self.clock)
        dv.addLayout(play)
        dv.addWidget(rule())
        self.progress = QtWidgets.QWidget()
        pl = QtWidgets.QHBoxLayout(self.progress)
        pl.setContentsMargins(36, 14, 36, 4)
        pl.setSpacing(16)
        self.progress_words = QtWidgets.QLabel("")
        self.progress_line = Line()
        self.progress_stop = Clickable(_("stop"), "dimlink")
        self.progress_stop.clicked.connect(self.stop_writing)
        pl.addWidget(self.progress_words)
        pl.addWidget(self.progress_line, 1)
        pl.addWidget(self.progress_stop)
        dv.addWidget(self.progress)
        self.text = QtWidgets.QTextEdit()
        self.text.setReadOnly(True)
        self.text.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.text.setViewportMargins(36, 18, 36, 18)
        dv.addWidget(self.text, 1)
        dv.addWidget(rule())
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(36, 12, 36, 14)
        foot.setSpacing(26)
        self.actions = {}
        for key, fn in (("write", self.write_clicked), ("copy", self.copy_text), ("save", self.save_copy), ("delete", self.delete_current)):
            c = Clickable("", "action")
            c.clicked.connect(fn)
            foot.addWidget(c)
            self.actions[key] = c
        self.actions["copy"].setText(_("copy the text"))
        self.actions["save"].setText(_("save a copy…"))
        self.actions["delete"].setText(_("delete"))
        foot.addStretch(1)
        dv.addLayout(foot)
        self.stack.addWidget(self.view)

        self.booth = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(self.booth)
        bl.setContentsMargins(60, 60, 60, 60)
        bl.addStretch(1)
        self.booth_clock = QtWidgets.QLabel("0:00")
        self.booth_clock.setObjectName("huge")
        self.booth_clock.setAlignment(QtCore.Qt.AlignCenter)
        bl.addWidget(self.booth_clock)
        self.booth_level = Line()
        bl.addSpacing(18)
        bl.addWidget(self.booth_level)
        bl.addSpacing(18)
        self.booth_words = QtWidgets.QLabel("")
        self.booth_words.setObjectName("dim")
        self.booth_words.setAlignment(QtCore.Qt.AlignCenter)
        bl.addWidget(self.booth_words)
        bl.addSpacing(26)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.booth_pause = Clickable("", "action")
        self.booth_pause.clicked.connect(self.pause_recording)
        row.addWidget(self.booth_pause)
        row.addStretch(1)
        bl.addLayout(row)
        bl.addStretch(2)
        self.stack.addWidget(self.booth)

        self.refresh_timer = QtCore.QTimer(self, singleShot=True, interval=0, timeout=self.after_change)
        self.store_changed.connect(self.refresh_timer.start)
        self.sync_ended.connect(self.after_sync)
        self.said.connect(self.say)
        self.saved.connect(self.after_saved)
        self.recorder.level.connect(self.booth_level.set)
        self.player.moved.connect(self.show_player)
        self.transcriber.changed.connect(self.show_progress)
        self.transcriber.done.connect(self.written)
        self.transcriber.failed.connect(self.not_written)
        self.tick = QtCore.QTimer(self, interval=250, timeout=self.show_booth)
        self.periodic = QtCore.QTimer(self, interval=SYNC_MINUTES * 60 * 1000, timeout=self.sync)
        self.periodic.start()

        for keys, fn in (("Ctrl+N", self.record_or_stop), ("Ctrl+O", self.import_dialog), ("Ctrl+F", self.focus_find),
                         ("Ctrl+T", self.toggle_theme), ("F5", self.sync), ("Ctrl+R", self.sync),
                         ("Ctrl+=", lambda: self.zoom(1)), ("Ctrl++", lambda: self.zoom(1)), ("Ctrl+-", lambda: self.zoom(-1)),
                         ("Ctrl+,", self.setup), ("Ctrl+Q", self.close), ("Delete", self.delete_current), ("F2", self.rename_current),
                         ("Space", self.space)):
            QtWidgets.QShortcut(QtGui.QKeySequence(keys), self, fn)

        self.apply_style()
        recovered = recover_sessions(self.store)
        if recovered:
            self.note = _("%1 recording(s) recovered from an interrupted session", recovered)
        self.refresh_list()
        last = self.cfg.get("last")
        if last and any(r.base == last for r in self.rows):
            self.open(last)
        elif self.rows:
            self.open(self.rows[0].base)
        else:
            self.show_welcome()
        self.update_status()
        if configured(self.cfg):
            QtCore.QTimer.singleShot(0, self.sync)

    # ---- look ------------------------------------------------------------------------

    def colours(self):
        return palette(self.theme)

    def arrow(self, fg):
        """The combo boxes' arrow with tiles: a small triangle in the text colour, as a picture."""
        os.makedirs(CONFIG_DIR, exist_ok=True)
        path = os.path.join(CONFIG_DIR, "arrow.png")
        img = QtGui.QImage(10, 6, QtGui.QImage.Format_ARGB32)
        img.fill(0)
        colour = QtGui.QColor(fg)
        colour.setAlphaF(0.7)
        pa = QtGui.QPainter(img)
        pa.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pa.setPen(QtCore.Qt.NoPen)
        pa.setBrush(colour)
        pa.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(0, 0), QtCore.QPointF(10, 0), QtCore.QPointF(5, 6)]))
        pa.end()
        img.save(path)
        return path

    def apply_style(self):
        bg, fg, accent, on_accent, tile, tile2, press, tiles = self.colours()
        dim, rl = rgba(fg, 0.55), rgba(fg, 0.25)
        s = self.font_size
        family = SANS_FAMILY
        sheet = f"""
            QMainWindow, QWidget {{ background: {bg}; color: {fg}; font-family: "{family}"; font-size: {s}pt; font-weight: 300; }}
            QLabel#dim {{ color: {dim}; }}
            QLabel#head {{ font-size: {s + 2}pt; padding-top: 10px; }}
            QLabel#big {{ font-size: {s + 9}pt; padding-bottom: 12px; }}
            QLabel#huge {{ font-size: {s + 40}pt; font-weight: 100; }}
            QLabel#gear {{ color: {dim}; font-size: {s + 3}pt; padding: 0 2px 0 8px; }}
            QLabel#gear:hover {{ color: {fg}; }}
            QLabel#choice {{ color: {dim}; padding: 2px 0; }}
            QLabel#choice:hover, QLabel#action:hover, QLabel#dimlink:hover {{ color: {fg}; }}
            QLabel#dimlink {{ color: {dim}; }}
            QLabel#action {{ font-size: {s + 1}pt; }}
            QLabel#action:disabled {{ color: {rl}; }}
            QLabel#play {{ font-size: {s + 7}pt; min-width: {s * 2}px; }}
            QLabel#record {{ background: {accent}; color: {on_accent}; font-size: {s + 7}pt; padding: 26px 22px; }}
            QLabel#recording {{ background: {bg}; color: {fg}; font-size: {s + 7}pt; padding: 25px 21px; border: 1px solid {fg}; }}
            QFrame#sep {{ background: {rl}; }}
            QLineEdit#find {{ border: none; border-bottom: 1px solid {rl}; padding: 14px 22px; }}
            QLineEdit#title {{ border: none; border-bottom: 1px solid {rl}; padding: 4px 0; margin-right: 14px; font-size: {s + 3}pt; selection-background-color: {accent}; selection-color: {on_accent}; }}
            QLineEdit#title:hover, QLineEdit#title:focus {{ border-bottom: 1px solid {fg}; }}
            QListWidget#rows {{ background: {bg}; border: none; outline: none; padding: 6px 0; }}
            QTextEdit {{ background: {bg}; color: {fg}; border: none; font-size: {s + 2}pt; selection-background-color: {accent}; selection-color: {on_accent}; }}
            QScrollArea {{ border: none; }}
            QScrollBar:vertical {{ background: {bg}; width: 6px; }} QScrollBar::handle:vertical {{ background: {rl}; min-height: 24px; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }} QScrollBar::add-page, QScrollBar::sub-page {{ background: {bg}; }}
            QMenu {{ background: {bg}; color: {fg}; border: 1px solid {rl}; padding: 4px 0; }}
            QMenu::item {{ padding: 6px 22px; }} QMenu::item:selected {{ background: {accent}; color: {on_accent}; }}
            QMenu::separator {{ height: 1px; background: {rl}; margin: 4px 0; }}
            QDialog QLineEdit, QComboBox, QSpinBox {{ background: {bg}; color: {fg}; border: 1px solid {rl}; padding: 6px; }}
            QComboBox QAbstractItemView {{ background: {bg}; color: {fg}; selection-background-color: {accent}; selection-color: {on_accent}; }}
            QCheckBox, QRadioButton {{ spacing: 8px; }}
            QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {fg}; padding: 6px 18px; }}
            QPushButton:default {{ background: {accent}; color: {on_accent}; border-color: {accent}; }}
            QPushButton#quiet {{ border: none; color: {dim}; padding: 6px 4px; text-align: left; }}
            QPushButton#quiet:hover {{ color: {fg}; }}
            QToolTip {{ background: {bg}; color: {fg}; border: 1px solid {rl}; }}
        """
        if tiles:
            sheet += f"""
            QLabel#choice {{ background: {tile}; border-radius: 10px; padding: 8px 14px; }}
            QLabel#choice:hover {{ background: {press}; }}
            QLabel#action {{ background: {tile}; border-radius: 10px; padding: 8px 18px; }}
            QLabel#action:hover {{ background: {press}; }}
            QLabel#play {{ background: {tile}; border-radius: 10px; padding: 4px 14px; }}
            QLabel#play:hover {{ background: {press}; }}
            QLabel#record {{ border-radius: 12px; margin: 4px 8px; }}
            QLabel#recording {{ background: {tile}; border: none; border-radius: 12px; margin: 4px 8px; padding: 26px 22px; }}
            QFrame#sep {{ background: {bg}; }}
            QLineEdit#find {{ background: {tile}; border: none; border-radius: 10px; margin: 8px 8px 3px 8px; padding: 10px 14px; }}
            QLineEdit#title, QLineEdit#title:hover, QLineEdit#title:focus {{ background: {tile}; border: none; border-radius: 10px; padding: 6px 14px; }}
            QLineEdit#title:hover, QLineEdit#title:focus {{ background: {press}; }}
            QMenu {{ background: {tile}; border: none; padding: 6px; }}
            QMenu::item {{ padding: 8px 18px; border-radius: 8px; }}
            QMenu::separator {{ height: 1px; background: {press}; margin: 4px 8px; }}
            QDialog QLineEdit, QComboBox, QSpinBox {{ background: {tile}; border: none; border-radius: 10px; padding: 8px 12px; }}
            QComboBox QAbstractItemView {{ background: {tile}; border: none; }}
            QComboBox::drop-down {{ border: none; width: 24px; }}
            QComboBox::down-arrow {{ image: url({self.arrow(fg).replace(chr(92), '/')}); width: 10px; height: 6px; }}
            QPushButton {{ background: {tile}; border: none; border-radius: 10px; padding: 8px 18px; }}
            QPushButton:hover {{ background: {press}; }}
            QPushButton:default {{ background: {accent}; color: {on_accent}; }}
            QPushButton#quiet, QPushButton#quiet:hover {{ background: transparent; border-radius: 0; padding: 6px 4px; }}
            QToolTip {{ background: {tile}; border: none; padding: 6px 8px; }}
            """
        self.setStyleSheet(sheet)
        self.import_box.setContentsMargins(8 if tiles else 22, 10, 8 if tiles else 22, 10)
        d = self.delegate
        d.fg, d.bg, d.accent, d.on_accent = QtGui.QColor(fg), QtGui.QColor(bg), QtGui.QColor(accent), QtGui.QColor(on_accent)
        d.tile, d.press, d.tiles = QtGui.QColor(tile), QtGui.QColor(press), tiles
        big = QtGui.QFont(family)
        big.setPointSize(s + 1)
        big.setWeight(QtGui.QFont.Light)
        small = QtGui.QFont(family)
        small.setPointSize(max(7, s - 2))
        small.setWeight(QtGui.QFont.Light)
        d.big, d.small = big, small
        for line in (self.where, self.progress_line, self.booth_level):
            line.fg, line.rl = QtGui.QColor(accent if tiles else fg), QtGui.QColor(fg)
            line.rl.setAlphaF(0.25)
            line.update()
        self.list.doItemsLayout()
        self.show_record_button()

    def toggle_theme(self):
        self.theme = next_theme(self.theme)
        self.cfg["theme"] = self.theme
        self.cfg.pop("dark", None)
        save_config(self.cfg)
        self.apply_style()

    def zoom(self, step):
        self.font_size = max(9, min(24, self.font_size + step))
        self.cfg["font_size"] = self.font_size
        save_config(self.cfg)
        self.apply_style()

    # ---- the list ----------------------------------------------------------------------

    def state_words(self, r):
        t = self.transcriber
        if t.working(r.base):
            return _("being transcribed… %1 %", int(t.share * 100))
        if t.waiting(r.base) or any(b == r.base for b, _l in self.wanted):
            return _("waiting to be transcribed")
        if r.base in self.busy_elsewhere and not r.has_text:
            return _("another computer is transcribing it")
        if r.error:
            return _("not transcribed")
        return _("transcribed") if r.has_text else _("sound only")

    def refresh_list(self):
        words = fold(self.find.text()).split()
        rows = self.store.recordings()
        if words:
            rows = [r for r in rows if all(w in fold(r.title) or w in self.store.text_folded(r) for w in words)]
        self.rows = rows
        self.list.blockSignals(True)
        self.list.clear()
        for r in rows:
            it = QtWidgets.QListWidgetItem(r.title)
            it.setData(QtCore.Qt.UserRole, r.base)
            it.setData(SUB, " · ".join((when_label(r.created), length_label(r.duration), self.state_words(r))))
            self.list.addItem(it)
        if not rows:
            it = QtWidgets.QListWidgetItem(_("nothing found") if words else
                                           _("No recording yet. « record » below starts one; a sound file dropped on this window is brought in and transcribed."))
            it.setFlags(QtCore.Qt.NoItemFlags)
            self.list.addItem(it)
        self.select_row(self.current)
        self.list.blockSignals(False)

    def select_row(self, base):
        for i in range(self.list.count()):
            if self.list.item(i).data(QtCore.Qt.UserRole) == base and base is not None:
                self.list.setCurrentRow(i)
                return
        self.list.setCurrentRow(-1)

    def list_moved(self, item, _before=None):
        base = item.data(QtCore.Qt.UserRole) if item else None
        if base and base != self.current and not self.recorder.active:
            self.open(base)

    def focus_find(self):
        self.find.setFocus()
        self.find.selectAll()

    def after_change(self):
        self.refresh_list()
        if self.current and not any(r.base == self.current for r in self.store.recordings()):
            self.current = None
            self.player.close()
            if not self.recorder.active:
                self.open(self.rows[0].base) if self.rows else self.show_welcome()
        elif self.current and self.stack.currentWidget() is self.view:
            self.show_recording()
        self.update_status()

    # ---- the right side ----------------------------------------------------------------

    def show_welcome(self):
        self.current = None
        self.welcome_title.setText(_("What is said, transcribed with care"))
        self.welcome_text.setText(_("Record with « record », or drop a sound file on this window. What was said is transcribed on this computer by Whisper large-v3, the language found by listening; nothing leaves this computer. A cloud folder in the settings shares the recordings with Reader's Recorder on your phone."))
        self.stack.setCurrentWidget(self.welcome)

    def open(self, base):
        r = self.store.get(base)
        if not r:
            return
        self.current = base
        self.cfg["last"] = base
        self.player.load(self.store.path(r.clean or r.name), r.duration / 1000)
        self.stack.setCurrentWidget(self.view)
        self.select_row(base)
        self.show_recording()

    def show_recording(self):
        r = self.store.get(self.current) if self.current else None
        if not r:
            return
        if not self.head.hasFocus() or getattr(self, "_head_base", None) != r.base:
            self.head.setText(r.title)
            self.head.setModified(False)
            self.head.setCursorPosition(0)
        self._head_base = r.base
        how = self.store.how(r.base) if r.has_text else {}
        bits = [when_label(r.created), length_label(r.duration)]
        if r.has_text:
            lang = language_name(how["language"]) if how.get("language") else ""
            if str(how.get("by", "")).startswith(APP + "-desktop"):
                words = _("transcribed here (%1)", model_label(how.get("model", "")))
            elif how:
                words = _("transcribed by a computer")
            else:
                words = _("transcribed by the phone")
            if lang:
                words += " · " + (_("%1, found by listening", lang) if how.get("heard") else lang)
            bits.append(words)
            if how.get("language_setting"):
                bits.append(_("the setting said %1, the recording speaks %2", language_name(how["language_setting"]), lang))
        elif r.error:
            bits.append(_("not transcribed: %1", r.error))
        if r.clean:
            bits.append(_("the cleaned copy plays"))
        self.info.setText(" · ".join(bits))
        text = self.store.read_text(r.base + ".txt") if r.has_text else ""
        points = self.store.read_text(r.base + ".resume.txt").strip() if r.summary else ""
        shown = (_("the main points") + "\n\n" + points + "\n\n— — —\n\n" if points else "") + text
        if shown != getattr(self, "_shown", None) or self.text.toPlainText() == "":
            self._shown = shown
            at = self.text.verticalScrollBar().value() if getattr(self, "_shown_base", None) == r.base else 0
            self.text.setPlainText(shown)
            self.text.verticalScrollBar().setValue(at)
        self._shown_base = r.base
        if not shown:
            self.text.setPlaceholderText(_("No transcript yet for this recording."))
        t = self.transcriber
        busy = t.working(r.base) or t.waiting(r.base) or any(b == r.base for b, _l in self.wanted)
        self.actions["write"].setText(_("stop transcribing") if busy else _("transcribe again…") if r.has_text else _("transcribe"))
        self.actions["copy"].setEnabled(bool(text))
        self.show_progress()
        self.show_player()

    def show_progress(self):
        t = self.transcriber
        base = self.current
        fetch = next((f for k, f in self.fetches.items() if k.startswith("model:") and f.running), None)
        if base and t.working(base):
            self.progress_words.setText(_("transcribing… %1 %", int(t.share * 100)) if t.share > 0
                                        else _("listening for the language…") if t.device else _("starting the engine…"))
            self.progress_line.set(t.share)
            self.progress.show()
        elif base and fetch and any(b == base for b, _l in self.wanted):
            self.progress_words.setText(_("fetching the model… %1 %", fetch.percent()))
            self.progress_line.set(fetch.percent() / 100)
            self.progress.show()
        elif base and t.waiting(base):
            self.progress_words.setText(_("waiting to be transcribed"))
            self.progress_line.set(0)
            self.progress.show()
        else:
            self.progress.hide()
        # the rows' second line follows without rebuilding the list
        for i in range(self.list.count()):
            b = self.list.item(i).data(QtCore.Qt.UserRole)
            r = next((r for r in self.rows if r.base == b), None)
            if r:
                self.list.item(i).setData(SUB, " · ".join((when_label(r.created), length_label(r.duration), self.state_words(r))))
        self.update_status()

    def show_player(self):
        p = self.player
        self.play.setText("❚❚" if p.playing else "▶")
        self.where.set(p.position / p.length if p.length else 0)
        self.clock.setText(f"{clock(p.position)} / {clock(p.length)}")

    def toggle_play(self):
        try:
            self.player.toggle()
        except Exception as e:
            self.trouble = _("this recording cannot be played: %1", str(e)[:120])
            self.update_status()

    def space(self):
        if isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit):
            return
        if self.stack.currentWidget() is self.view:
            self.toggle_play()

    # ---- recording ---------------------------------------------------------------------

    def show_record_button(self):
        on = self.recorder.active
        self.record_button.setObjectName("recording" if on else "record")
        self.record_button.setText("■  " + _("stop") if on else "●  " + _("record"))
        self.record_button.style().unpolish(self.record_button)
        self.record_button.style().polish(self.record_button)

    def record_or_stop(self):
        if self.saving:
            return
        if self.recorder.active:
            self.stop_recording()
            return
        self.player.pause() if self.player.playing else None
        try:
            self.recorder.start(self.cfg.get("microphone", ""))
        except OSError as e:
            self.trouble = str(e)
            self.update_status()
            return
        self.trouble = ""
        self.booth_pause.setText("❚❚  " + _("pause"))
        self.booth_words.setText(_("recording — the window can be left behind other windows"))
        self.booth_level.set(0)
        self.stack.setCurrentWidget(self.booth)
        self.tick.start()
        self.show_booth()
        self.show_record_button()
        self.update_status()

    def show_booth(self):
        if self.recorder.active:
            self.booth_clock.setText(clock(self.recorder.seconds()))

    def pause_recording(self):
        if not self.recorder.active:
            return
        on = not self.recorder.paused
        self.recorder.pause(on)
        self.booth_pause.setText(("●  " + _("carry on")) if on else ("❚❚  " + _("pause")))
        self.booth_words.setText(_("paused") if on else _("recording — the window can be left behind other windows"))

    def stop_recording(self, then_quit=False):
        self.tick.stop()
        pcm, rate, channels, created, seconds = self.recorder.stop()
        self.show_record_button()
        self.saving = True
        self.booth_words.setText(_("putting the recording away…"))
        self.booth_pause.setText("")

        def work():
            try:
                self.saved.emit(raw_to_recording(self.store, pcm, rate, channels, created) or "")
            except Exception as e:
                self.saved.emit(e)
        if then_quit:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def after_saved(self, result):
        self.saving = False
        if isinstance(result, Exception):
            self.trouble = _("the recording could not be put away: %1 — its raw sound is kept and will be recovered", str(result)[:120])
        elif result:
            self.refresh_list()
            self.open(result)
            if self.cfg.get("auto", True):
                self.write_down(result)
            self.sync()
        else:
            self.note = _("too short to keep")
        if self.stack.currentWidget() is self.booth:
            self.open(self.rows[0].base) if self.rows else self.show_welcome()
        self.update_status()

    # ---- bringing files in -------------------------------------------------------------

    def import_dialog(self):
        exts = " ".join("*." + e for e in AUDIO_EXTS)
        paths, _f = QtWidgets.QFileDialog.getOpenFileNames(self, _("bring in a sound file…"), self.cfg.get("import_dir") or os.path.expanduser("~"),
                                                           _("sound files") + f" ({exts});;*")
        if paths:
            self.cfg["import_dir"] = os.path.dirname(paths[0])
            self.import_files(paths)

    def import_files(self, paths):
        """Each file is copied into the folder under its own name as the title, dated as the file is."""
        last, refused = None, []
        for p in paths:
            ext = p.rpartition(".")[2].lower()
            if ext not in AUDIO_EXTS or not os.path.isfile(p):
                refused.append(os.path.basename(p))
                continue
            try:
                title = os.path.splitext(os.path.basename(p))[0]
                last = self.store.add(p, created=int(os.path.getmtime(p) * 1000), title=title, named=True)
                if self.cfg.get("auto", True):
                    self.write_down(last)
            except (OSError, ValueError) as e:
                refused.append(f"{os.path.basename(p)} ({e})")
        self.trouble = _("not brought in: %1", ", ".join(refused)) if refused else ""
        if last:
            self.refresh_list()
            self.open(last)
            self.sync()
        self.update_status()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            QtCore.QTimer.singleShot(0, lambda: self.import_files(paths))

    # ---- writing down ------------------------------------------------------------------

    def write_clicked(self):
        r = self.store.get(self.current) if self.current else None
        if not r:
            return
        t = self.transcriber
        if t.working(r.base) or t.waiting(r.base) or any(b == r.base for b, _l in self.wanted):
            self.stop_writing()
        elif not r.has_text:
            self.write_down(r.base)
        else:
            self.language_menu(r)

    def language_menu(self, r):
        """Which language is spoken? — asked when a recording is written down again: the usual
        reason is a transcript in the wrong language."""
        menu = QtWidgets.QMenu(self)
        how = self.store.how(r.base)
        title = menu.addAction(_("Which language is spoken?"))
        title.setEnabled(False)
        menu.addSeparator()
        menu.addAction(_("found by listening")).setData("")
        for code in SPOKEN:
            label = language_name(code) + ("  ·  " + _("as transcribed now") if how.get("language") == code else "")
            menu.addAction(label).setData(code)
        more = menu.addMenu(_("another language"))
        for code in LANGUAGE_NAMES:
            if code not in SPOKEN:
                more.addAction(language_name(code)).setData(code)
        picked = menu.exec_(self.actions["write"].mapToGlobal(QtCore.QPoint(0, -menu.sizeHint().height())))
        if picked is not None and picked.data() is not None:
            self.write_down(r.base, language=picked.data(), sure=bool(picked.data()))

    def write_down(self, base, language=None, sure=False):
        """Queues a recording for the engine; asks for the model first when it is not here."""
        r = self.store.get(base)
        if not r:
            return
        key = self.cfg.get("model", DEFAULT_MODEL)
        folder, _ours = find_model(key)
        if not folder:
            if not any(b == base for b, _l in self.wanted):
                self.wanted.append((base, (language, sure)))
            fetch = self.fetches.get("model:" + key)
            if not (fetch and fetch.running):
                if self.ask(_("Transcribing needs the Whisper model « %1 » (%2), fetched once from huggingface.co and kept on this computer. Fetch it now?",
                              model_label(key), size_label(MODELS[key]["bytes"])), _("fetch"), _("not now")):
                    self.fetch_model(key)
                else:
                    self.wanted = []
            self.show_recording()
            return
        if language is None:
            language = str(r.meta.get("language") or "").strip() or self.cfg.get("language", "")
            if language == "auto":
                language = ""
        device, dirs = best_device(self.cfg)
        self.transcriber.add({"base": base, "audio": self.store.path(r.name), "model_dir": folder, "model": key,
                              "language": language, "language_sure": sure, "words": self.cfg.get("words", ""),
                              "device": device, "library_dirs": dirs})
        if configured(self.cfg):
            threading.Thread(target=remote_mark_busy, args=(dict(self.cfg), base, True), daemon=True).start()
        if self.current == base:
            self.show_recording()

    def stop_writing(self):
        base = self.current
        self.wanted = [(b, l) for b, l in self.wanted if b != base]
        self.transcriber.cancel(base)
        if configured(self.cfg):
            threading.Thread(target=remote_mark_busy, args=(dict(self.cfg), base, False), daemon=True).start()
        self.show_recording()

    def written(self, base, result):
        job_model = self.cfg.get("model", DEFAULT_MODEL)
        segments = result.get("segments") or []
        text = paragraphs(segments) or "(" + _("no speech heard") + ")\n"
        timed = {"language": result.get("language", ""), "speakers": False, "heard": bool(result.get("heard")),
                 "by": f"{APP}-desktop/{VERSION}", "model": job_model, "device": result.get("device", ""), "segments": segments}
        if result.get("language_setting"):
            timed["language_setting"] = result["language_setting"]
        if self.store.get(base):
            self.store.set_transcript(base, text, timed)
        if configured(self.cfg):
            threading.Thread(target=remote_mark_busy, args=(dict(self.cfg), base, False), daemon=True).start()
            self.sync()

    def not_written(self, base, why):
        if self.store.get(base):
            self.store.write_text(base + ".error.txt", why + "\n")
            self.store.changed()
        if configured(self.cfg):
            threading.Thread(target=remote_mark_busy, args=(dict(self.cfg), base, False), daemon=True).start()

    def fetch_model(self, key):
        fetch = Fetch(lambda progress, stop: fetch_model(key, progress, stop), self)
        self.fetches["model:" + key] = fetch
        fetch.moved.connect(self.show_progress)
        fetch.ended.connect(lambda why, k=key: self.model_fetched(k, why))
        fetch.start()
        self.update_status()

    def model_fetched(self, key, why):
        if why:
            self.trouble = _("the model was not fetched: %1 — what came down is kept, « transcribe » carries on", why)
            self.wanted = []
        else:
            wanted, self.wanted = self.wanted, []
            for base, (language, sure) in wanted:
                self.write_down(base, language, sure)
        self.show_recording()
        self.update_status()

    def fetch_gpu(self):
        fetch = Fetch(lambda progress, stop: fetch_gpu_libraries(progress, stop), self)
        self.fetches["gpu"] = fetch
        fetch.moved.connect(self.update_status)
        fetch.ended.connect(lambda why: (setattr(self, "trouble", _("the graphics card's libraries were not fetched: %1", why) if why else ""), self.update_status()))
        fetch.start()

    def ask(self, question, yes, no):
        box = QtWidgets.QDialog(self)
        box.setWindowTitle("reader's recorder")
        page = scrolling_page(box)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(16)
        words = QtWidgets.QLabel(question)
        words.setWordWrap(True)
        lay.addWidget(words)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        b_no = QtWidgets.QPushButton(no)
        b_no.setAutoDefault(False)
        b_no.clicked.connect(box.reject)
        b_yes = QtWidgets.QPushButton(yes)
        b_yes.setDefault(True)
        b_yes.clicked.connect(box.accept)
        row.addWidget(b_no)
        row.addWidget(b_yes)
        lay.addLayout(row)
        Fit(box, 60, page)
        return box.exec_() == QtWidgets.QDialog.Accepted

    # ---- one recording's actions -------------------------------------------------------

    def title_typed(self):
        r = self.store.get(self.current) if self.current else None
        if not r or not self.head.isModified():
            return
        self.head.setModified(False)
        title = self.head.text().strip()
        if title == r.title:
            return
        if self.transcriber.working(r.base) or self.transcriber.waiting(r.base):
            self.note = _("the title can be changed once the transcription is done")
            self.head.setText(r.title)
            self.update_status()
            return
        self.player.close()
        try:
            new, moves = self.store.rename(r, title)
        except OSError as e:
            self.trouble = str(e)
            self.update_status()
            return
        self.current = new
        if moves and configured(self.cfg):
            cfg = dict(self.cfg)
            threading.Thread(target=lambda: (remote_rename(cfg, moves), self.sync_ended.emit(None)), daemon=True).start()
        self.refresh_list()
        self.open(new)

    def rename_current(self):
        if self.stack.currentWidget() is self.view:
            self.head.setFocus()
            self.head.selectAll()

    def copy_text(self):
        r = self.store.get(self.current) if self.current else None
        if r and r.has_text:
            QtWidgets.QApplication.clipboard().setText(self.store.read_text(r.base + ".txt"))
            self.note = _("text copied")
            self.update_status()

    def save_copy(self):
        r = self.store.get(self.current) if self.current else None
        if not r:
            return
        menu = QtWidgets.QMenu(self)
        a_sound = menu.addAction(_("the sound (%1)", r.ext))
        a_text = menu.addAction(_("the text (.txt)"))
        a_text.setEnabled(r.has_text)
        picked = menu.exec_(self.actions["save"].mapToGlobal(QtCore.QPoint(0, -menu.sizeHint().height())))
        if picked is None:
            return
        ext = r.ext if picked is a_sound else "txt"
        name = safe_title(r.title, 80) or "recording"
        path, _f = QtWidgets.QFileDialog.getSaveFileName(self, _("save a copy…"), os.path.join(self.cfg.get("save_dir") or os.path.expanduser("~"), f"{name}.{ext}"))
        if not path:
            return
        try:
            shutil.copyfile(self.store.path(r.name if picked is a_sound else r.base + ".txt"), path)
            self.cfg["save_dir"] = os.path.dirname(path)
            self.note = _("saved: %1", path)
        except OSError as e:
            self.trouble = str(e)
        self.update_status()

    def delete_current(self):
        if isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit) or self.stack.currentWidget() is not self.view:
            return
        r = self.store.get(self.current) if self.current else None
        if not r:
            return
        where = _("here and in the cloud folder") if configured(self.cfg) else _("for good")
        if not self.ask(_("Delete « %1 » %2?", r.title, where), _("delete"), _("keep")):
            return
        self.transcriber.cancel(r.base)
        self.player.close()
        index = next((i for i, x in enumerate(self.rows) if x.base == r.base), 0)
        self.store.delete(r)
        self.current = None
        self.refresh_list()
        if self.rows:
            self.open(self.rows[min(index, len(self.rows) - 1)].base)
        else:
            self.show_welcome()
        self.sync()

    # ---- the cloud folder --------------------------------------------------------------

    def sync(self):
        if not configured(self.cfg):
            return
        if self.syncing:
            self.sync_again = True
            return
        self.syncing = True
        self.update_status()
        cfg = dict(self.cfg)

        def work():
            try:
                self.sync_ended.emit(sync_run(self.store, cfg, note=self.said.emit, stop=lambda: self.quitting))
            except WebDavError as e:
                self.sync_ended.emit(str(e))
            except Exception as e:
                self.sync_ended.emit(f"{type(e).__name__}: {e}"[:160])
        threading.Thread(target=work, daemon=True).start()

    def after_sync(self, result):
        if result is None:              # a rename's files moved on the server: the list is right already
            return
        self.syncing = False
        self.note = ""
        if isinstance(result, str):
            self.sync_failed, self.sync_words = True, result
        else:
            self.sync_failed = False
            self.busy_elsewhere = result["busy"] - ({self.transcriber.job["base"]} if self.transcriber.job else set())
            self.sync_words = _("in step with the cloud folder, %1", datetime.now().strftime("%H:%M"))
            if self.cfg.get("auto_phone") and not self.quitting:
                for r in self.store.recordings():
                    if not r.has_text and not r.error and r.base not in self.busy_elsewhere and r.duration > 500 \
                            and str(r.meta.get("app", "")) != APP + "-desktop" and find_model(self.cfg.get("model", DEFAULT_MODEL))[0]:
                        self.write_down(r.base)
        if self.sync_again and not self.quitting:
            self.sync_again = False
            QtCore.QTimer.singleShot(0, self.sync)
        self.refresh_list()
        self.update_status()

    def say(self, words):
        self.note = words
        self.update_status()

    def status_clicked(self):
        if self.trouble:
            self.trouble = ""
            self.update_status()
        elif configured(self.cfg):
            self.sync()
        else:
            self.setup()

    def update_status(self):
        t = self.transcriber
        gpu = self.fetches.get("gpu")
        model = next(((k, f) for k, f in self.fetches.items() if k.startswith("model:") and f.running), None)
        if self.trouble:
            words = self.trouble
        elif self.recorder.active:
            words = _("recording…")
        elif model:
            words = _("fetching the model… %1 %", model[1].percent())
        elif gpu and gpu.running:
            words = _("graphics card: fetching what it needs… %1 %", gpu.percent())
        elif t.job:
            more = len(t.queue)
            words = _("transcribing… %1 %", int(t.share * 100)) + (" · " + _("%1 waiting", more) if more else "") \
                + (" · " + (_("graphics card") if t.device == "cuda" else _("processor")) if t.device else "")
        elif self.syncing:
            words = self.note or _("syncing…")
        elif self.note:
            words = self.note
        elif not configured(self.cfg):
            words = _("on this computer only")
        elif self.sync_failed:
            words = _("not in step: %1", self.sync_words)
        else:
            words = self.sync_words or _("cloud folder set")
        self.status.setToolTip(words + ("\n" + _("click: sync now") if configured(self.cfg) and not self.trouble else ""))
        elide(self.status, words)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QtCore.QTimer.singleShot(0, self.update_status)

    def setup(self):
        dlg = SettingsDialog(self)
        before = (folder_url(self.cfg), self.cfg.get("username"), self.cfg.get("password"), self.store.root)
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        save_config(self.cfg)
        self.theme, self.font_size = theme_of(self.cfg), int(self.cfg.get("font_size", 13))
        self.apply_style()
        root = self.cfg.get("folder_here") or self.store.root
        if root != self.store.root:
            self.player.close()
            self.store = Store(root)
            self.store.on_change = self.store_changed.emit
            self.current = None
            try:
                os.remove(sync_state_file())        # another folder: nothing is known to be in step
            except OSError:
                pass
            self.refresh_list()
            self.open(self.rows[0].base) if self.rows else self.show_welcome()
        if before != (folder_url(self.cfg), self.cfg.get("username"), self.cfg.get("password"), self.store.root):
            self.sync_words, self.sync_failed = "", False
            self.sync()
        self.update_status()

    def closeEvent(self, e):
        if self.recorder.active:
            self.stop_recording(then_quit=True)
        self.quitting = True
        self.transcriber.cancel_all()
        for f in self.fetches.values():
            f.stopped = True
        self.player.close()
        save_config(self.cfg)
        e.accept()
        QtWidgets.QApplication.quit()
