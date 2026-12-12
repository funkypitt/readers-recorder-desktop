#!/usr/bin/env python3
"""The window, driven as a person would, without a screen, a microphone or a model: the engine
is the real process with a canned answer (a « canned.json » where the model would be), the
microphone a stand-in that hands the recorder a spoken-length tone.
usage: python tests/test_ui.py [folder for the screenshots]      TEST_LANG=fr_FR.UTF-8 to pick the language"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = tempfile.mkdtemp(prefix="rr-ui-")
SHOTS = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else None
os.environ["READERS_RECORDER_HOME"] = os.path.join(WORK, "home")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LANG"] = os.environ.get("TEST_LANG", "en_US.UTF-8")
os.environ.pop("LC_ALL", None)
os.environ.pop("LC_MESSAGES", None)
spec = importlib.util.spec_from_file_location("rr", os.path.join(HERE, "readers_recorder.py"))
rr = importlib.util.module_from_spec(spec)
sys.modules["rr"] = rr
spec.loader.exec_module(rr)
import numpy as np      # noqa: E402
from PyQt5 import QtCore, QtWidgets     # noqa: E402

done = failed = 0
LANG = rr._LANG


def check(name, ok, detail=""):
    global done, failed
    done += 1
    if ok:
        print(f"ok    {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


app = QtWidgets.QApplication(sys.argv[:1])
rr.load_bundled_fonts()


def spin(seconds=0.05):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def until(test, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if test():
            return True
        time.sleep(0.02)
    return False


def shot(widget, name):
    spin(0.2)
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        widget.grab().save(os.path.join(SHOTS, f"{LANG}-{name}.png"))


def squeezed(window):
    """Widgets drawn smaller than what they ask for: a text cut, a field crushed."""
    out = []
    for w in window.findChildren(QtWidgets.QWidget):
        if not w.isVisible() or isinstance(w, (QtWidgets.QScrollBar, QtWidgets.QAbstractItemView)) or w.parent() is None:
            continue
        if isinstance(w, (QtWidgets.QLineEdit, QtWidgets.QComboBox, QtWidgets.QPushButton, QtWidgets.QCheckBox, QtWidgets.QRadioButton, QtWidgets.QSpinBox)) \
                or (isinstance(w, QtWidgets.QLabel) and not w.wordWrap() and w.objectName() != "dim"):
            need = w.minimumSizeHint()
            if w.height() < need.height() - 1 or w.width() < need.width() - 1:
                out.append(f"{type(w).__name__} « {getattr(w, 'text', lambda: '')()[:30]} » {w.width()}x{w.height()} < {need.width()}x{need.height()}")
    return out


# the model's stand-in, where the app looks for the careful model
SAID = [{"start": 0.0, "end": 3.2, "text": "Bonjour à tous, nous commençons la séance."},
        {"start": 3.4, "end": 7.0, "text": "Le premier point concerne le budget de l'année prochaine."},
        {"start": 9.5, "end": 12.0, "text": "Nous y reviendrons en fin de matinée."}]
model = os.path.join(rr.models_dir(), "large-v3")
os.makedirs(model)
with open(os.path.join(model, "canned.json"), "w", encoding="utf-8") as f:
    json.dump({"language": "fr", "heard": True, "segments": SAID, "device": "cpu", "seconds": 12.0, "pace": 0.15}, f)
with open(os.path.join(model, ".complete"), "w") as f:
    f.write("test")


class Buffer(QtCore.QBuffer):
    pass


class Source(QtCore.QObject):
    def stop(self):
        pass


def fake_microphone(recorder):
    """The recorder believes in a microphone; the test speaks into it with `speak(seconds)`."""
    buffer = Buffer()
    buffer.open(QtCore.QIODevice.ReadWrite)
    recorder.pick = lambda wanted: type("Info", (), {"isFormatSupported": lambda self, fmt: True})()
    recorder.open_input = lambda info, fmt: (Source(recorder), buffer)

    def speak(seconds):
        t = np.arange(int(48000 * seconds)) / 48000
        data = (np.sin(2 * np.pi * 220 * t) * 0.2 * 32767).astype("<i2").tobytes()
        at = buffer.pos()
        buffer.seek(buffer.size())
        buffer.write(data)
        buffer.seek(at)
        buffer.readyRead.emit()
    return speak


# ---- an empty app ---------------------------------------------------------------------------
w = rr.Main()
w.show()
spin(0.3)
check("opens on a welcome, and says where the recordings are", w.stack.currentWidget() is w.welcome and w.list.count() == 1 and w.status.toolTip() == rr._("on this computer only"), w.status.toolTip())
check("nothing is squeezed in the empty window", not squeezed(w), squeezed(w))
shot(w, "1-welcome")

# ---- recording ------------------------------------------------------------------------------
speak = fake_microphone(w.recorder)
w.record_or_stop()
check("« record » opens the booth", w.recorder.active and w.stack.currentWidget() is w.booth and w.record_button.text().startswith("■"))
speak(2.0)
spin(0.4)
check("the clock runs and the level shows", w.booth_clock.text() == "0:02" and w.booth_level.share > 0.5, (w.booth_clock.text(), w.booth_level.share))
shot(w, "2-recording")
w.pause_recording()
speak(1.0)
spin(0.1)
check("paused: what is said is not kept", abs(w.recorder.seconds() - 2.0) < 0.01, w.recorder.seconds())
w.pause_recording()
speak(1.5)
spin(0.1)
raw = w.recorder.pcm
check("the sound is on the disk as it comes", os.path.getsize(raw) == int(3.5 * 48000) * 2, os.path.getsize(raw))
w.record_or_stop()
check("« stop » puts the recording away and opens it", until(lambda: not w.saving and w.current and w.stack.currentWidget() is w.view), (w.saving, w.current))
r = w.store.get(w.current)
check("it is an .m4a of the length recorded, the raw sound gone", r and r.ext == "m4a" and 3300 <= r.duration <= 3700 and not os.path.exists(raw), r and (r.ext, r.duration))
check("it is transcribed by itself", until(lambda: w.store.get(w.current).has_text, 60), w.transcriber.error)
spin(0.3)
r = w.store.get(w.current)
check("the first words become its title", r.title == "Bonjour à tous, nous commençons la séance…" and w.head.text() == r.title, r.title)
check("the text is shown", w.text.toPlainText().startswith("Bonjour à tous") and w.text.toPlainText().rstrip().endswith("fin de matinée."), repr(w.text.toPlainText()))
check("how it was transcribed is said", "français" in w.info.text() and rr._("%1, found by listening", "français") in w.info.text(), w.info.text())
how = w.store.how(r.base)
check("the timed text names this app and the model", how.get("by", "").startswith("readers-recorder-desktop/") and how.get("model") == "large-v3" and how.get("language") == "fr", how)
check("the row says where it stands", rr._("transcribed") in w.list.item(0).data(rr.SUB), w.list.item(0).data(rr.SUB))
check("nothing is squeezed around a recording", not squeezed(w), squeezed(w))
shot(w, "3-transcribed")

# ---- a title typed -------------------------------------------------------------------------
w.head.setFocus()
w.head.selectAll()
w.head.insert("Séance du matin")
w.head.editingFinished.emit()
spin(0.3)
r = w.store.get(w.current)
check("a title typed in the field renames the files", r and r.named and r.title == "Séance du matin" and r.base.endswith("_Séance du matin") and r.has_text, r and r.base)

# ---- a file brought in ----------------------------------------------------------------------
t = np.arange(48000 * 3) / 48000
pcm = os.path.join(WORK, "x.pcm")
with open(pcm, "wb") as f:
    f.write((np.sin(2 * np.pi * 300 * t) * 0.2 * 32767).astype("<i2").tobytes())
rr.encode_m4a(pcm, 48000, 1, os.path.join(WORK, "Entretien avec Anne.m4a"))
w.import_files([os.path.join(WORK, "Entretien avec Anne.m4a"), os.path.join(WORK, "x.pcm")])
spin(0.2)
check("a sound file comes in under its own name; what is not sound is said", w.store.get(w.current).title == "Entretien avec Anne" and "x.pcm" in w.status.toolTip(), w.status.toolTip())
shot(w, "4-transcribing")
check("… and is transcribed", until(lambda: w.store.get(w.current).has_text, 60))
check("two recordings, the newer first", w.list.count() == 2)
w.status_clicked()

# ---- finding --------------------------------------------------------------------------------
w.find.setText("budget")
spin(0.1)
check("found by a word that was said", w.list.count() == 2, w.list.count())
w.find.setText("entretien")
spin(0.1)
check("found by a word of the title", w.list.count() == 1 and w.list.item(0).text() == "Entretien avec Anne")
w.find.setText("zzz")
spin(0.1)
check("nothing found is said", w.list.count() == 1 and w.list.item(0).data(QtCore.Qt.UserRole) is None)
w.find.setText("")

# ---- stopping a transcription ----------------------------------------------------------------
with open(os.path.join(model, "canned.json"), "w", encoding="utf-8") as f:
    json.dump({"language": "fr", "heard": True, "segments": SAID, "pace": 3.0}, f)
base = w.current
os.remove(w.store.path(base + ".txt"))
w.store.changed()
spin(0.2)
check("without its text it offers « transcribe »", w.actions["write"].text() == rr._("transcribe"), w.actions["write"].text())
w.write_clicked()
check("the engine starts", until(lambda: w.transcriber.working(base) and w.transcriber.process is not None, 10))
spin(0.5)
check("… and the same place now stops it", w.actions["write"].text() == rr._("stop transcribing") and w.progress.isVisible(), w.actions["write"].text())
w.write_clicked()
check("stopped at once, nothing written", until(lambda: not w.transcriber.busy(), 5) and not w.store.get(base).has_text and not w.store.get(base).error)

# ---- the engine fails -------------------------------------------------------------------------
with open(os.path.join(model, "canned.json"), "w", encoding="utf-8") as f:
    f.write("{ not json")
w.write_clicked()
until(lambda: bool(w.store.get(base).error), 20)
spin(0.3)
check("a failure is said on the recording, in a line", rr._("not transcribed") in w.list.item(0).data(rr.SUB) and rr._("not transcribed: %1", "") in w.info.text(),
      (w.store.get(base).error, w.list.item(0).data(rr.SUB)))
with open(os.path.join(model, "canned.json"), "w", encoding="utf-8") as f:
    json.dump({"language": "de", "heard": True, "language_setting": "fr", "segments": [{"start": 0, "end": 2, "text": "Guten Morgen."}], "pace": 0.05}, f)
w.write_clicked()
check("asked again, it is transcribed and the failure forgotten", until(lambda: w.store.get(base).has_text, 20) and not w.store.get(base).error)
spin(0.2)
check("a setting that gave way to the language heard is said", "Deutsch" in w.info.text() and "français" in w.info.text(), w.info.text())

# ---- settings ---------------------------------------------------------------------------------
def person(d):
    """What a person does in the settings, in place of the dialog's own loop."""
    d.show()
    spin(0.3)
    check("nothing is squeezed in the settings", not squeezed(d), squeezed(d))
    check("the settings fit the screen", d.height() <= QtWidgets.QApplication.primaryScreen().availableGeometry().height(), d.height())
    states = [d.model_rows[k][1].text() for k in d.model_rows]
    check("each model says where it stands", states[0].startswith(rr._("installed · %1", "")[:6]) and rr.size_label(rr.MODELS["large-v3-turbo"]["bytes"]) in states[1], states)
    shot(d, "5-settings")
    d.words.setText("Gallaz, vipassanā")
    d.server.setText("123456")
    d.user.setText("anne")
    d.theme.setCurrentIndex(d.theme.findData("SAUGE"))
    d.save()
    return d.result()


rr.SettingsDialog.exec_ = person
w.sync = lambda: None                   # no server in this test
w.setup()
spin(0.2)
check("saving keeps the words, the server's address in full, the colours", w.cfg["words"] == "Gallaz, vipassanā" and w.cfg["server"] == "https://123456.connect.kdrive.infomaniak.com"
      and w.theme == "SAUGE", (w.cfg.get("server"), w.theme))
shot(w, "6-sage")
check("nothing is squeezed with a colour theme", not squeezed(w), squeezed(w))
w.cfg["server"] = ""

# ---- deleting ---------------------------------------------------------------------------------
w.ask = lambda *a: True
n = len(w.store.recordings())
w.list.setFocus()
w.delete_current()
spin(0.2)
check("deleting removes the recording and opens its neighbour", len(w.store.recordings()) == n - 1 and w.current and w.stack.currentWidget() is w.view)
w.delete_current()
spin(0.2)
check("the last one gone: back to the welcome", not w.store.recordings() and w.stack.currentWidget() is w.welcome)

# ---- the first transcription, the model not here yet ----------------------------------------------
shutil.rmtree(model)
os.environ["HF_HOME"] = os.path.join(WORK, "no-hub")          # nor in another program's cache
asked = []
w.ask = lambda question, yes, no: asked.append(question) or True


def pretend_fetch(key, progress=None, stop=None):
    """In place of 3 GB from huggingface.co: the canned model, after a moment."""
    for i in range(1, 4):
        time.sleep(0.2)
        progress(i * 1_000_000_000, 3_000_000_000)
    os.makedirs(model)
    with open(os.path.join(model, "canned.json"), "w", encoding="utf-8") as f:
        json.dump({"language": "fr", "heard": True, "segments": SAID, "pace": 0.05}, f)
    with open(os.path.join(model, ".complete"), "w") as f:
        f.write("test")
    return model


rr.fetch_model = pretend_fetch
w.import_files([os.path.join(WORK, "Entretien avec Anne.m4a")])
spin(0.3)
check("without the model, the first transcription asks before fetching it", len(asked) == 1 and rr.size_label(rr.MODELS["large-v3"]["bytes"]) in asked[0], asked)
check("the fetching is shown on the recording and in the status line", w.progress.isVisible() and "%" in w.progress_words.text() and "%" in w.status.toolTip(),
      (w.progress_words.text(), w.status.toolTip()))
check("once the model is here the recording is transcribed, without being asked again", until(lambda: w.store.get(w.current).has_text, 30) and len(asked) == 1)
w.delete_current()
spin(0.2)

# ---- a recording cut short by a crash -----------------------------------------------------------
os.makedirs(rr.session_dir(), exist_ok=True)
lost = os.path.join(rr.session_dir(), "1765500000000.pcm")
with open(lost, "wb") as f:
    f.write(np.zeros(48000 * 2, "<i2").tobytes())
with open(lost + ".json", "w") as f:
    json.dump({"rate": 48000, "channels": 1, "created": 1765500000000}, f)
w.quitting = True
w.close()
spin(0.1)
w = rr.Main()
w.show()
spin(0.3)
check("a recording cut short is recovered at the next start", len(w.store.recordings()) == 1 and not os.path.exists(lost) and w.status.toolTip().startswith("1 ") or "1" in w.status.toolTip(), w.status.toolTip())
w.quitting = True
w.close()
shutil.rmtree(WORK, ignore_errors=True)
print(f"\n{done - failed} of {done} checks passed ({LANG})")
os._exit(1 if failed else 0)
