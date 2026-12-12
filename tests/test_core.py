#!/usr/bin/env python3
"""The parts that need no window and no model: names as the phone gives them, the folder of
recordings, the paragraphs, the credentials file, and the sync — two computers and a « phone »
around a real WebDAV server (wsgidav, started here on a free port; WSGIDAV=path to its command).
usage: python tests/test_core.py"""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = tempfile.mkdtemp(prefix="rr-core-")
os.environ["READERS_RECORDER_HOME"] = os.path.join(WORK, "home")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LANG"] = "en_US.UTF-8"
os.environ.pop("LC_ALL", None)
os.environ.pop("LC_MESSAGES", None)
spec = importlib.util.spec_from_file_location("rr", os.path.join(HERE, "readers_recorder.py"))
rr = importlib.util.module_from_spec(spec)
sys.modules["rr"] = rr
spec.loader.exec_module(rr)
import numpy as np      # noqa: E402

done = failed = 0


def check(name, ok, detail=""):
    global done, failed
    done += 1
    if ok:
        print(f"ok    {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def tone(path, seconds=2.0, rate=48000):
    t = np.arange(int(rate * seconds)) / rate
    with open(path + ".pcm", "wb") as f:
        f.write((np.sin(2 * np.pi * 330 * t) * 0.3 * 32767).astype("<i2").tobytes())
    rr.encode_m4a(path + ".pcm", rate, 1, path)
    os.remove(path + ".pcm")
    return path


# ---- names --------------------------------------------------------------------------------
created = int(time.mktime((2026, 12, 12, 10, 32, 0, 0, 0, -1)) * 1000)
check("stamp", rr.stamp_of(created) == "2026-12-12_10-32", rr.stamp_of(created))
check("base, untitled", rr.base_of(created, "12 dec 2026, 10:32", False, "ab12") == "2026-12-12_10-32_ab12")
check("base, titled", rr.base_of(created, '  Réunion: budget / 2027?  ', True, "ab12") == "2026-12-12_10-32_Réunion budget 2027")
check("title from a transcript", rr.title_from("Bonjour à tous, nous allons commencer la séance de ce matin par un point.") == "Bonjour à tous, nous allons commencer la…",
      rr.title_from("Bonjour à tous, nous allons commencer la séance de ce matin par un point."))
check("no title from nothing", rr.title_from("(no speech heard)") is None and rr.title_from("") is None)
check("lengths", (rr.length_label(42_000), rr.length_label(125_000), rr.length_label(3_725_000)) == ("42 s", "2 min 05", "1 h 02"))
check("a bare kDrive number is its address", rr.normalize_server("123456") == "https://123456.connect.kdrive.infomaniak.com"
      and rr.normalize_server("cloud.example.org/dav/") == "https://cloud.example.org/dav")

# ---- paragraphs ---------------------------------------------------------------------------
segs = [{"start": 0, "end": 4, "text": "One sentence. " + "word " * 60 + "end."}, {"start": 6, "end": 9, "text": "After a pause."},
        {"start": 9.2, "end": 12, "text": "Right behind."}, {"start": 12.1, "end": 13, "text": ""}]
text = rr.paragraphs(segs)
check("a pause after a full sentence breaks the paragraph", text.count("\n\n") == 1 and text.endswith("Right behind.\n"), repr(text[-80:]))
check("no segments, no text", rr.paragraphs([]) == "")

# ---- the folder ---------------------------------------------------------------------------
sound = tone(os.path.join(WORK, "tone.m4a"))
store = rr.Store(os.path.join(WORK, "a"))
base = store.add(sound, created=created)
r = store.get(base)
check("a recording enters under the phone's naming", base.startswith("2026-12-12_10-32_") and len(base) == 21 and r.ext == "m4a", base)
check("its length is measured", 1900 <= r.duration <= 2200, r.duration)
check("untitled: the date is its title", not r.named and r.title == rr.default_title(created), r.title)
store.set_transcript(base, "Bonjour à tous. Ceci est un essai.\n", {"language": "fr", "heard": True, "by": "readers-recorder-desktop/1", "model": "large-v3", "segments": []})
r = store.get(base)
check("transcribed: the first words are its title", r.has_text and r.title == "Bonjour à tous. Ceci est un essai", r.title)
check("how it was transcribed is kept", store.how(base).get("language") == "fr" and store.how(base).get("heard") is True)
new, moves = store.rename(r, "Essai du matin")
r = store.get(new)
check("a typed title goes into the file names", new == "2026-12-12_10-32_Essai du matin" and r.named and r.title == "Essai du matin" and len(moves) == 4, (new, moves))
check("every file followed", sorted(store.names()) == sorted(new + s for s in (".m4a", ".json", ".txt", ".segments.json")), sorted(store.names()))
back, moves = store.rename(r, "")
r = store.get(back)
check("a blank title goes back to the automatic one", not r.named and r.title.startswith("Bonjour") and back != new and back.startswith("2026-12-12_10-32_"), (back, r.title))
# a phone's files, as its Sync.kt leaves them
phone = "2026-12-11_08-15_Courses"
shutil.copy(sound, store.path(phone + ".m4a"))
store.write_text(phone + ".json", json.dumps({"title": "Courses", "createdAt": created - 86_400_000, "durationMs": 2000, "language": "", "app": "readers-recorder"}))
store.write_text(phone + ".txt", "Du pain, du lait.\n")
store.write_text(phone + ".resume.txt", "- du pain\n- du lait\n")
shutil.copy(sound, store.path(phone + "_nettoye.m4a"))
r = store.get(phone)
check("a phone's recording is read as the phone means it", r and r.named and r.title == "Courses" and r.has_text and r.summary and r.clean == phone + "_nettoye.m4a",
      r and (r.named, r.title, r.has_text, r.summary, r.clean))
check("the cleaned copy is not a recording of its own", len(store.recordings()) == 2, [x.base for x in store.recordings()])
check("newest first", [x.base for x in store.recordings()][0] == back)
check("found by what was said", "pain" in store.text_folded(r))
gone = store.delete(r)
check("deleting takes every file of the recording", len(gone) == 5 and not any(n.startswith(phone) for n in store.names()), gone)
try:
    store.add(os.path.join(WORK, "notes.pdf"))
    check("what is not sound is refused", False)
except (ValueError, OSError):
    check("what is not sound is refused", True)

# ---- credentials --------------------------------------------------------------------------
cfg = {"server": "https://dav.example.org", "folder": "Recordings", "username": "anne", "password": "pässwört"}
path = os.path.join(WORK, "creds.json")
with open(path, "w", encoding="utf-8") as f:
    json.dump({"format": "readers-credentials", "version": 1, "readers-notes": {"server": "https://n.example.org", "username": "n", "password": "p", "folder": "Notes"}}, f)
other = {}
check("another app's server and login, never its folder", "Reader's Notes" in rr.import_credentials(other, path) and other == {"server": "https://n.example.org", "username": "n", "password": "p"}, other)
rr.export_credentials(cfg, path)
data = json.load(open(path, encoding="utf-8"))
check("export keeps the other apps' sections", "readers-notes" in data and data["readers-recorder"] == cfg)
got = {}
rr.import_credentials(got, path)
check("import reads this app's section", got == cfg, got)

# ---- sync ---------------------------------------------------------------------------------
wsgidav = os.environ.get("WSGIDAV") or shutil.which("wsgidav") or os.path.join(os.path.dirname(sys.executable), "wsgidav")
if not os.path.exists(wsgidav):
    print("no wsgidav: the sync is not tested")
    failed += 1
else:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    root = os.path.join(WORK, "dav")
    os.makedirs(root)
    server = subprocess.Popen([wsgidav, "--host", "127.0.0.1", "--port", str(port), "--root", root, "--auth", "anonymous", "--no-config"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cfg = {"server": f"http://127.0.0.1:{port}", "folder": "Recordings", "username": "u", "password": "p"}
        for _i in range(100):
            try:
                rr.WebDav("u", "p", timeout=5).exists(cfg["server"] + "/")
                break
            except rr.WebDavError:
                time.sleep(0.1)
        remote = os.path.join(root, "Recordings")

        def sync(st, state):
            """One pass for one « computer »: each has its own memory of the last sync."""
            rr.sync_state_file = lambda: state
            return rr.sync_run(st, cfg)

        a, sa = rr.Store(os.path.join(WORK, "a")), os.path.join(WORK, "sync-a.json")
        b, sb = rr.Store(os.path.join(WORK, "b")), os.path.join(WORK, "sync-b.json")
        res = sync(a, sa)
        check("first sync sends what is here", res["up"] == 4 and sorted(os.listdir(remote)) == sorted(a.names()), (res, os.listdir(remote)))
        # the phone drops a recording and its description
        shutil.copy(sound, os.path.join(remote, phone + ".m4a"))
        with open(os.path.join(remote, phone + ".json"), "w", encoding="utf-8") as f:
            json.dump({"title": "Courses", "createdAt": created - 86_400_000, "durationMs": 2000, "language": "", "app": "readers-recorder"}, f)
        res = sync(a, sa)
        check("what the phone dropped comes down", res["down"] == 2 and a.get(phone) and a.get(phone).title == "Courses", res)
        res = sync(b, sb)
        check("a second computer gets everything", res["down"] == 6 and len(b.recordings()) == 2, res)
        check("nothing moves when nothing changed", sync(a, sa) == {"down": 0, "up": 0, "busy": set()} and sync(b, sb)["down"] == 0)
        # transcribed on a: the text reaches the server, then b
        a.set_transcript(phone, "Du pain, du lait.\n", {"language": "fr", "segments": []})
        res = sync(a, sa)
        check("a transcript made here goes up", res["up"] == 2 and os.path.exists(os.path.join(remote, phone + ".txt")), res)
        res = sync(b, sb)
        check("… and down to the other computer", res["down"] == 2 and b.get(phone).has_text, res)
        # the phone transcribes again: its text replaces the one here
        time.sleep(1.1)
        with open(os.path.join(remote, phone + ".txt"), "w", encoding="utf-8") as f:
            f.write("Du pain, du lait et des œufs.\n")
        res = sync(b, sb)
        check("a text changed on the server comes down", res["down"] == 1 and "œufs" in b.read_text(phone + ".txt"), res)
        # changed on both sides: this computer's stays
        time.sleep(1.1)
        a.write_text(phone + ".txt", "Du pain, du lait, des œufs, du beurre.\n")
        res = sync(a, sa)
        check("changed on both sides: this computer's version stays", res["up"] == 1 and "beurre" in open(os.path.join(remote, phone + ".txt"), encoding="utf-8").read(), res)
        # deleted on b: gone from the server, then set aside on a
        b.delete(b.get(phone))
        sync(b, sb)
        check("deleted here: deleted on the server", not any(n.startswith(phone) for n in os.listdir(remote)), os.listdir(remote))
        sync(a, sa)
        aside = os.path.join(rr.DATA_DIR, "removed")
        kept = [n for _r, _d, files in os.walk(aside) for n in files]
        check("deleted elsewhere: set aside here, not destroyed", a.get(phone) is None and phone + ".m4a" in kept, kept)
        # renamed on a: the server's files move, nothing is sent again
        r = a.recordings()[0]
        new, moves = a.rename(r, "Séance du 12")
        rr.sync_state_file = lambda: sa
        rr.remote_rename(cfg, moves)
        res = sync(a, sa)
        check("a rename moves the server's files without sending them again", res == {"down": 0, "up": 1, "busy": set()} and new + ".m4a" in os.listdir(remote)
              and not any(n.startswith(r.base) for n in os.listdir(remote)), (res, sorted(os.listdir(remote))))
        res = sync(b, sb)
        check("the other computer follows the rename", [x.title for x in b.recordings()] == ["Séance du 12"], [x.title for x in b.recordings()])
        # a computer at work on a recording
        rr.remote_mark_busy(cfg, new, True)
        check("« busy » is seen by the others and is not a file to fetch", sync(b, sb)["busy"] == {new} and not b.names() & {new + ".busy"})
        rr.remote_mark_busy(cfg, new, False)
        check("… and gone when the work is done", sync(b, sb)["busy"] == set())
        bad = dict(cfg, server=f"http://127.0.0.1:{port + 1}")
        try:
            rr.sync_run(a, bad)
            check("an unreachable server is said, in words", False)
        except rr.WebDavError as e:
            check("an unreachable server is said, in words", "reach" in str(e), str(e))
    finally:
        server.terminate()

shutil.rmtree(WORK, ignore_errors=True)
print(f"\n{done - failed} of {done} checks passed")
sys.exit(1 if failed else 0)
