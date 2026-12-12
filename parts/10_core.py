def _(key, *args):
    s = _TR.get(_LANG, {}).get(key, key)
    for i, a in enumerate(args):
        s = s.replace("%" + str(i + 1), str(a))
    return s


# ------------------------------------------------------------------------------------------
# Names: the phone's rules (data/Store.kt), so both sides call a recording and its files alike
# ------------------------------------------------------------------------------------------

AUDIO_EXTS = ("m4a", "mp3", "ogg", "opus", "wav", "flac", "aac", "amr", "3gp", "mp4", "webm", "wma", "mka")
# what lies beside <base>.<ext>: the description, the transcript, the listening copy (the phone's
# .m4a, a workstation's .mp3) and its report, the timed text, the main points, a failure
SIDECARS = (".json", ".txt", "_nettoye.m4a", "_nettoye.mp3", "_nettoyage.json", ".segments.json", ".resume.txt", ".error.txt")
_BAD = re.compile(r'[\\/:*?"<>|\n\r\t]')
_STAMP = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})(?:_|$)")


def now_ms():
    return int(time.time() * 1000)


def stamp_of(created_ms):
    return datetime.fromtimestamp(created_ms / 1000).strftime("%Y-%m-%d_%H-%M")


def safe_title(title, most=60):
    return re.sub(r"\s+", " ", _BAD.sub(" ", title.strip())).strip()[:most].strip()


def base_of(created_ms, title, named, token):
    """The stem every file of a recording shares: date and time, then the title when it was typed
    by hand (an automatic one changes when the transcript comes), else a few letters of its own."""
    t = safe_title(title)
    return f"{stamp_of(created_ms)}_{t}" if named and t else f"{stamp_of(created_ms)}_{token}"


def month_name(month):
    return QtCore.QLocale(_LANG if _LANG in _TR else "en").monthName(month, QtCore.QLocale.ShortFormat)


def default_title(created_ms):
    d = datetime.fromtimestamp(created_ms / 1000)
    return f"{d.day} {month_name(d.month)} {d.year}, {d:%H:%M}".lower()


def when_label(created_ms):
    d = datetime.fromtimestamp(created_ms / 1000)
    today = date.today()
    if d.date() == today:
        return _("today") + " " + d.strftime("%H:%M")
    if d.date() == today - timedelta(days=1):
        return _("yesterday") + " " + d.strftime("%H:%M")
    return (f"{d.day} {month_name(d.month)}" + (f" {d.year}" if d.year != today.year else "")).lower() + " " + d.strftime("%H:%M")


def length_label(ms):
    s = int(round(ms / 1000))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min" + (f" {s % 60:02d}" if s < 600 else "")
    return f"{s // 3600} h {s % 3600 // 60:02d}"


def clock(seconds):
    s = int(max(0, seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def title_from(transcript):
    """The transcript's first words as a title (about 40 characters, cut at a word); None when
    there is nothing usable."""
    text = re.sub(r"\s+", " ", (transcript or "").strip())
    if not text or text.startswith("("):
        return None
    if len(text) <= 44:
        return text.rstrip(".,;:!? ")
    cut = text[:44]
    at = cut.rfind(" ")
    return cut[:at if at > 20 else 44].rstrip(".,;:!? -—") + "…"


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


LANGUAGE_NAMES = {"fr": "français", "en": "English", "de": "Deutsch", "es": "español", "pt": "português", "ru": "русский",
                  "it": "italiano", "nl": "Nederlands", "pl": "polski", "sv": "svenska", "da": "dansk", "no": "norsk",
                  "fi": "suomi", "is": "íslenska", "cs": "čeština", "el": "ελληνικά", "tr": "Türkçe", "uk": "українська",
                  "ro": "română", "hu": "magyar", "ca": "català", "ar": "العربية", "he": "עברית", "hi": "हिन्दी",
                  "zh": "中文", "ja": "日本語", "ko": "한국어", "th": "ไทย", "vi": "Tiếng Việt", "id": "Indonesia",
                  "si": "සිංහල", "my": "မြန်မာ", "bo": "བོད་སྐད", "sa": "संस्कृतम्", "la": "latina"}


def language_name(code):
    return LANGUAGE_NAMES.get(code, code)


# ------------------------------------------------------------------------------------------
# The recordings: plain files in one folder, named as on the server. Nothing else is the truth:
# what the folder holds is what the list shows.
#
#   <base>.<ext>             the recording as it was made            <base>.json   title, date, length
#   <base>.txt               the transcript, in paragraphs           <base>.segments.json   its timed lines
#   <base>_nettoye.m4a/.mp3  the listening copy (phone, workstation) <base>.resume.txt      the main points
# ------------------------------------------------------------------------------------------

class Recording:
    __slots__ = ("base", "ext", "meta", "created", "duration", "named", "title", "has_text", "clean", "summary",
                 "error", "how", "size")

    def __init__(self, base, ext):
        self.base, self.ext = base, ext
        self.meta, self.created, self.duration, self.named, self.title = {}, 0, 0, False, ""
        self.has_text, self.clean, self.summary, self.error, self.how, self.size = False, None, False, "", {}, 0

    @property
    def name(self):
        return f"{self.base}.{self.ext}"


class Store:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.on_change = None
        self._lengths = {}          # name → (size, mtime, milliseconds): a length is measured once
        self._texts = {}            # base → (mtime, folded text), for the search
        self.lock = threading.RLock()

    def path(self, name):
        return os.path.join(self.root, name)

    def changed(self):
        if self.on_change:
            self.on_change()

    def names(self):
        try:
            return {n for n in os.listdir(self.root) if os.path.isfile(os.path.join(self.root, n))}
        except OSError:
            return set()

    @staticmethod
    def is_audio(name):
        stem, dot, ext = name.rpartition(".")
        return bool(dot) and ext.lower() in AUDIO_EXTS and not stem.endswith("_nettoye") and not name.startswith(".")

    def read_json(self, name):
        try:
            with open(self.path(name), encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def read_text(self, name):
        try:
            with open(self.path(name), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def write_text(self, name, text):
        tmp = self.path(name + ".part")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        replace(tmp, self.path(name))

    def length(self, name):
        """Milliseconds of sound in a file; measured once, then remembered while the file is the same."""
        p = self.path(name)
        try:
            st = os.stat(p)
        except OSError:
            return 0
        known = self._lengths.get(name)
        if known and known[0] == st.st_size and known[1] == st.st_mtime:
            return known[2]
        ms = audio_length_ms(p)
        self._lengths[name] = (st.st_size, st.st_mtime, ms)
        return ms

    def recordings(self):
        """Newest first."""
        names = self.names()
        out = []
        for n in names:
            if not self.is_audio(n):
                continue
            base, _dot, ext = n.rpartition(".")
            r = Recording(base, ext)
            r.meta = self.read_json(base + ".json") if base + ".json" in names else {}
            m = _STAMP.match(base)
            try:
                r.created = int(r.meta.get("createdAt") or 0)
            except (TypeError, ValueError):
                r.created = 0
            if not r.created and m:
                try:
                    r.created = int(datetime(*(int(x) for x in m.groups())).timestamp() * 1000)
                except ValueError:
                    pass
            try:
                st = os.stat(self.path(n))
                r.size = st.st_size
                if not r.created:
                    r.created = int(st.st_mtime * 1000)
            except OSError:
                continue
            try:
                r.duration = int(r.meta.get("durationMs") or 0)
            except (TypeError, ValueError):
                r.duration = 0
            if r.duration <= 0:
                r.duration = self.length(n)
            r.has_text = base + ".txt" in names
            r.summary = base + ".resume.txt" in names
            r.clean = next((base + s for s in ("_nettoye.m4a", "_nettoye.mp3") if base + s in names), None)
            if base + ".error.txt" in names and not r.has_text:
                r.error = (self.read_text(base + ".error.txt").splitlines() or [""])[0].strip()[:160]
            given = str(r.meta.get("title") or "").strip()
            rest = base[m.end():] if m else base
            # typed by hand: said so by this app's own description, else read off the file's name
            # (the phone puts a title in the name only when it was typed)
            r.named = bool(r.meta["named"]) if "named" in r.meta else bool(given and rest == safe_title(given)) or (not m and not given)
            if r.named:
                r.title = given or rest
            else:
                r.title = (title_from(self.read_text(base + ".txt")) if r.has_text else None) or default_title(r.created)
            out.append(r)
        out.sort(key=lambda r: (-r.created, r.base))
        return out

    def get(self, base):
        return next((r for r in self.recordings() if r.base == base), None)

    def how(self, base):
        """Who wrote the transcript down and in which language, from the timed text."""
        d = self.read_json(base + ".segments.json")
        return {k: d[k] for k in ("language", "heard", "language_setting", "by", "model", "device") if k in d}

    def text_folded(self, r):
        p = self.path(r.base + ".txt")
        try:
            mt = os.stat(p).st_mtime
        except OSError:
            return ""
        known = self._texts.get(r.base)
        if not known or known[0] != mt:
            known = self._texts[r.base] = (mt, fold(self.read_text(r.base + ".txt")))
        return known[1]

    def files_of(self, base, ext=None):
        names = self.names()
        wanted = [base + s for s in SIDECARS] + [f"{base}.{e}" for e in ([ext] if ext else AUDIO_EXTS)]
        return [n for n in wanted if n in names]

    def free_base(self, base):
        names = self.names()
        taken = {n.rpartition(".")[0] for n in names if self.is_audio(n)}
        out, i = base, 2
        while out in taken:
            out, i = f"{base} {i}", i + 1
        return out

    def write_meta(self, r_base, title, created, duration, named, language=""):
        self.write_text(r_base + ".json", json.dumps({"title": title, "createdAt": created, "durationMs": duration,
                                                      "language": language, "named": named, "app": APP + "-desktop"},
                                                     ensure_ascii=False, indent=2))

    def add(self, src, created=None, title="", named=False, keep=True, duration=None):
        """A sound file enters the folder under the phone's naming; returns its base."""
        with self.lock:
            ext = src.rpartition(".")[2].lower()
            if ext not in AUDIO_EXTS:
                raise ValueError(_("not a sound file this app knows: %1", os.path.basename(src)))
            created = created or now_ms()
            base = self.free_base(base_of(created, title, named, uuid.uuid4().hex[:4]))
            dst = self.path(f"{base}.{ext}")
            if keep:
                shutil.copyfile(src, dst + ".part")
                replace(dst + ".part", dst)
            else:
                move(src, dst)
            ms = duration if duration is not None else self.length(f"{base}.{ext}")
            self.write_meta(base, title if named else default_title(created), created, ms, named)
        self.changed()
        return base

    def rename(self, r, title):
        """A title typed by hand (blank: back to the automatic one); the files follow. Returns
        (new base, [(old name, new name)…])."""
        with self.lock:
            title = title.strip()
            named = bool(safe_title(title))
            m = _STAMP.match(r.base)
            created = r.created
            if m:
                # the date and time already in the name stay as they are: they were written in
                # the time zone of the device that made the recording
                stamp = r.base[:16]
                token = r.base[m.end():] if (not r.named and r.base[m.end():]) else uuid.uuid4().hex[:4]
                new = f"{stamp}_{safe_title(title)}" if named else f"{stamp}_{token}"
            else:
                new = safe_title(title) if named else r.base
            moves = []
            if new != r.base:
                new = self.free_base(new)
                for n in self.files_of(r.base, r.ext):
                    target = new + n[len(r.base):]
                    move(self.path(n), self.path(target))
                    moves.append((n, target))
            self.write_meta(new, title if named else default_title(created), created, r.duration, named,
                            str(r.meta.get("language") or ""))
        self.changed()
        return new, moves

    def delete(self, r):
        with self.lock:
            gone = self.files_of(r.base, r.ext)
            for n in gone:
                try:
                    remove(self.path(n))
                except OSError:
                    pass
        self.changed()
        return gone

    def set_language(self, r, code):
        """The language picked for this one recording ("" = the setting's)."""
        meta = dict(r.meta)
        meta.setdefault("title", r.title)
        meta.setdefault("createdAt", r.created)
        meta["language"] = code
        self.write_text(r.base + ".json", json.dumps(meta, ensure_ascii=False, indent=2))
        self.changed()

    def set_transcript(self, base, text, timed):
        with self.lock:
            self.write_text(base + ".segments.json", json.dumps(timed, ensure_ascii=False, indent=1))
            self.write_text(base + ".txt", text)
            for n in (base + ".error.txt",):
                if os.path.exists(self.path(n)):
                    remove(self.path(n))
        self.changed()


# ------------------------------------------------------------------------------------------
# WebDAV
# ------------------------------------------------------------------------------------------

class WebDavError(Exception):
    pass


def encode_segment(s):
    return quote(s, safe="")


def normalize_server(s):
    """A bare kDrive number becomes its WebDAV address, as on the phone; https is assumed."""
    s = s.strip().rstrip("/")
    if re.fullmatch(r"\d{3,}", s):
        return f"https://{s}.connect.kdrive.infomaniak.com"
    if s and "://" not in s:
        s = "https://" + s
    return s


def configured(cfg):
    return bool(cfg.get("server") and cfg.get("username"))


def folder_url(cfg):
    folder = (cfg.get("folder") or "Recordings").strip().strip("/") or "Recordings"
    return normalize_server(cfg.get("server", "")) + "/" + "/".join(encode_segment(p) for p in folder.split("/")) + "/"


class WebDav:
    def __init__(self, username, password, timeout=60):
        self.s = requests.Session()
        # As bytes: left as text, a password with an accent would be sent in Latin-1, which no
        # server that counts in UTF-8 (and the phone does) takes for the same password.
        self.s.auth = (username.encode("utf-8"), password.encode("utf-8"))
        self.s.headers["User-Agent"] = f"{APP}-desktop/{VERSION}"
        self.timeout = (min(15, timeout), timeout)

    def _req(self, method, url, body=None, depth=None, headers=None, content_type="text/plain; charset=utf-8", allow=(), stream=False):
        h = dict(headers or {})
        if depth is not None:
            h["Depth"] = str(depth)
        if body is not None:
            h["Content-Type"] = content_type
        try:
            r = self.s.request(method, url, data=body.encode("utf-8") if isinstance(body, str) else body, headers=h, timeout=self.timeout, stream=stream)
        except requests.RequestException:
            raise WebDavError(_("cannot reach the server"))
        if r.status_code == 401:
            raise WebDavError(_("wrong username or password"))
        if r.status_code >= 400 and r.status_code not in allow:
            raise WebDavError(f"{method}: HTTP {r.status_code}")
        return r

    @staticmethod
    def _etag(v):
        if not v:
            return None
        v = v.strip()
        if v.startswith("W/"):
            v = v[2:]
        return v.strip('"') or None

    _PROPS = '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:getcontentlength/><d:resourcetype/></d:prop></d:propfind>'

    def list(self, url):
        """The files directly inside the folder: name → {"etag", "size"}."""
        r = self._req("PROPFIND", url, self._PROPS, depth=1, content_type="application/xml; charset=utf-8")
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise WebDavError(_("not a WebDAV folder at this address"))
        here = unquote(urlparse(url).path).rstrip("/")
        out = {}
        for resp in root.iter("{DAV:}response"):
            href = resp.findtext("{DAV:}href")
            if not href:
                continue
            path = unquote(urlparse(urljoin(url, href.strip())).path).rstrip("/")
            if path == here or resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None:
                continue
            try:
                size = int(resp.findtext(".//{DAV:}getcontentlength") or -1)
            except ValueError:
                size = -1
            out[path.rsplit("/", 1)[-1]] = {"etag": self._etag(resp.findtext(".//{DAV:}getetag")), "size": size}
        return out

    def etag_of(self, url):
        r = self._req("PROPFIND", url, self._PROPS, depth=0, content_type="application/xml; charset=utf-8", allow=(404,))
        if r.status_code == 404:
            return None
        try:
            return self._etag(ET.fromstring(r.content).findtext(".//{DAV:}getetag"))
        except ET.ParseError:
            return None

    def put_text(self, url, text):
        r = self._req("PUT", url, text)
        return self._etag(r.headers.get("ETag")) or self.etag_of(url)

    def put_file(self, url, path):
        with open(path, "rb") as f:
            r = self._req("PUT", url, f, content_type="application/octet-stream")
        return self._etag(r.headers.get("ETag")) or self.etag_of(url)

    def download(self, url, out):
        """False when the server does not have it."""
        r = self._req("GET", url, allow=(404,), stream=True)
        if r.status_code == 404:
            return False
        with open(out + ".part", "wb") as f:
            for chunk in r.iter_content(256 * 1024):
                f.write(chunk)
        replace(out + ".part", out)
        return True

    def move(self, src, dst):
        """Renames a file on the server without sending it again; never overwrites."""
        self._req("MOVE", src, headers={"Destination": dst, "Overwrite": "F"})

    def delete(self, url):
        self._req("DELETE", url, allow=(404,))

    def exists(self, url):
        return self._req("PROPFIND", url, depth=0, allow=(404,)).status_code != 404

    def mkdirs(self, url):
        if self.exists(url):
            return
        u = urlparse(url)
        path = ""
        for seg in [s for s in u.path.strip("/").split("/") if s]:
            path += "/" + seg
            at = f"{u.scheme}://{u.netloc}{path}/"
            if not self.exists(at):
                self._req("MKCOL", at, allow=(405, 301))


# ------------------------------------------------------------------------------------------
# Sync: the folder here and the folder on the server hold the same files, under the same names
# (the phone's: sync/Sync.kt). What is new on one side goes to the other; what was deleted on one
# side since the last sync is deleted on the other — here, into a « removed » folder kept beside
# the settings rather than for good. A file changed on both sides keeps this computer's version:
# the careful transcript is what this app is for.
#
# <base>.busy on the server says a computer is writing that recording down: nobody else starts.
# ------------------------------------------------------------------------------------------

def syncable(name):
    if name.startswith(".") or name.endswith((".part", ".tmp", ".busy")):
        return False
    return Store.is_audio(name) or name.endswith(SIDECARS)


def sync_state_file():
    return os.path.join(DATA_DIR, "sync.json")


def _where(cfg):
    return folder_url(cfg) + "|" + cfg.get("username", "")


def read_sync_state(cfg):
    try:
        with open(sync_state_file(), encoding="utf-8") as f:
            d = json.load(f)
        if d.get("where") == _where(cfg) and isinstance(d.get("files"), dict):
            return d["files"]
    except (OSError, ValueError):
        pass
    return {}


def write_sync_state(cfg, files):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = sync_state_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"where": _where(cfg), "files": files}, f, indent=1)
    replace(tmp, sync_state_file())


def _local_mark(store, name):
    try:
        st = os.stat(store.path(name))
        return [st.st_size, int(st.st_mtime * 1000)]
    except OSError:
        return None


def set_aside(store, name):
    """A file deleted elsewhere leaves the folder for « removed », where it can still be found."""
    there = os.path.join(DATA_DIR, "removed", date.today().isoformat())
    os.makedirs(there, exist_ok=True)
    try:
        move(store.path(name), os.path.join(there, name))
    except OSError:
        pass


def empty_old_removed(days=30):
    root = os.path.join(DATA_DIR, "removed")
    try:
        for d in os.listdir(root):
            try:
                if (date.today() - date.fromisoformat(d)).days > days:
                    remove_tree(os.path.join(root, d))
            except ValueError:
                pass
    except OSError:
        pass


def sync_run(store, cfg, note=None, stop=None):
    """One pass. Returns {"down", "up", "busy"}: files fetched, files sent, the bases a computer
    is writing down right now."""
    say = note or (lambda *_a: None)
    dav = WebDav(cfg.get("username", ""), cfg.get("password", ""))
    folder = folder_url(cfg)
    dav.mkdirs(folder)
    remote = dav.list(folder)
    busy = {n[:-5] for n in remote if n.endswith(".busy")}
    remote = {n: v for n, v in remote.items() if syncable(n)}
    state = read_sync_state(cfg)
    local = {n for n in store.names() if syncable(n)}
    down = up = 0
    changed = False

    def save():
        write_sync_state(cfg, state)

    # the small files first, then the sound, newest first: the list fills before the long downloads
    order = sorted(set(remote) | local | set(state), key=lambda n: (Store.is_audio(n), n if not Store.is_audio(n) else ""), reverse=False)
    order = [n for n in order if not Store.is_audio(n)] + sorted((n for n in order if Store.is_audio(n)), reverse=True)
    for n in order:
        if stop and stop():
            break
        url = folder + encode_segment(n)
        known, there, here = state.get(n), remote.get(n), n in local
        try:
            if there and not here:
                if known:                                   # deleted here since the last sync
                    dav.delete(url)
                    state.pop(n, None)
                else:
                    say(_("fetching %1", n))
                    if dav.download(url, store.path(n)):
                        state[n] = {"etag": there["etag"], "local": _local_mark(store, n)}
                        down += 1
                        changed = True
            elif here and not there:
                if known:                                   # deleted elsewhere since the last sync
                    set_aside(store, n)
                    state.pop(n, None)
                    changed = True
                else:
                    say(_("sending %1", n))
                    state[n] = {"etag": dav.put_file(url, store.path(n)), "local": _local_mark(store, n)}
                    up += 1
            elif here and there:
                mark = _local_mark(store, n)
                if not known:
                    # met for the first time on both sides: the same file when the sizes agree
                    if there["size"] == mark[0] or Store.is_audio(n):
                        state[n] = {"etag": there["etag"], "local": mark}
                    else:
                        state[n] = {"etag": dav.put_file(url, store.path(n)), "local": mark}
                        up += 1
                elif known.get("local") != mark:            # changed here (and perhaps there too): this one stays
                    state[n] = {"etag": dav.put_file(url, store.path(n)), "local": mark}
                    up += 1
                elif there["etag"] and known.get("etag") != there["etag"]:
                    if dav.download(url, store.path(n)):
                        state[n] = {"etag": there["etag"], "local": _local_mark(store, n)}
                        down += 1
                        changed = True
            else:
                state.pop(n, None)
        except WebDavError:
            save()
            raise
        if (down + up) % 5 == 4:
            save()
            if changed:
                store.changed()
    save()
    if changed:
        store.changed()
    empty_old_removed()
    return {"down": down, "up": up, "busy": busy}


def remote_rename(cfg, moves):
    """After a rename here: the server's files take the new names without being sent again."""
    dav = WebDav(cfg.get("username", ""), cfg.get("password", ""), timeout=30)
    folder = folder_url(cfg)
    state = read_sync_state(cfg)
    for old, new in moves:
        if old in state:
            try:
                dav.move(folder + encode_segment(old), folder + encode_segment(new))
                state[new] = state.pop(old)
                # some servers give a moved file a new ETag: without asking, the next sync would
                # take it for a file changed there and fetch it again
                state[new]["etag"] = dav.etag_of(folder + encode_segment(new)) or state[new].get("etag")
            except WebDavError:
                pass            # the next sync deletes the old name there and sends the new one
    write_sync_state(cfg, state)


def remote_mark_busy(cfg, base, on):
    try:
        dav = WebDav(cfg.get("username", ""), cfg.get("password", ""), timeout=20)
        url = folder_url(cfg) + encode_segment(base + ".busy")
        if on:
            dav.put_text(url, time.strftime("%Y-%m-%d %H:%M:%S") + " " + APP + "-desktop")
        else:
            dav.delete(url)
    except WebDavError:
        pass


# ------------------------------------------------------------------------------------------
# Config and the Reader's credentials file (one JSON file, one section per app; this app's
# section is the phone's: "readers-recorder", so a file exported there sets this one up)
# ------------------------------------------------------------------------------------------

def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    replace(tmp, CONFIG_FILE)


CREDENTIAL_KEYS = ("server", "folder", "username", "password")
CREDENTIALS_FORMAT = "readers-credentials"
# when this app's section is absent: another app's server and login (never its folder)
CREDENTIAL_FALLBACK = {"readers-notes": "Reader's Notes", "readers-scanner": "Reader's Scanner"}


def export_credentials(cfg, path):
    path = os.path.expanduser(path)
    data = {}
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, encoding="utf-8") as f:
            try:
                data = json.load(f)
            except ValueError:
                raise ValueError(_("not a Reader's credentials file"))
        if not isinstance(data, dict) or data.get("format") != CREDENTIALS_FORMAT:
            raise ValueError(_("not a Reader's credentials file"))
    data.update({"format": CREDENTIALS_FORMAT, "version": 1})
    data[APP] = {k: cfg[k] for k in CREDENTIAL_KEYS if cfg.get(k) not in (None, "")}
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    replace(path + ".tmp", path)
    return path


def import_credentials(cfg, path):
    with open(os.path.expanduser(path), encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError:
            raise ValueError(_("not a Reader's credentials file"))
    if not isinstance(data, dict) or data.get("format") != CREDENTIALS_FORMAT:
        raise ValueError(_("not a Reader's credentials file"))
    section, keys, message = data.get(APP), CREDENTIAL_KEYS, _("credentials imported")
    if not isinstance(section, dict) or not section:
        other = next((n for n in CREDENTIAL_FALLBACK if isinstance(data.get(n), dict) and data[n].get("server")), None)
        if other is None:
            raise ValueError(_("this file holds nothing for %1", "Reader's Recorder"))
        section, keys = data[other], ("server", "username", "password")
        message = _("server and login taken from %1", CREDENTIAL_FALLBACK[other])
    for k in keys:
        if k in section:
            cfg[k] = section[k]
    return message


def credentials_cli(argv):
    for flag in ("--export-credentials", "--import-credentials"):
        if flag in argv:
            i = argv.index(flag)
            if i + 1 >= len(argv):
                print(f"{flag} FILE", file=sys.stderr); sys.exit(2)
            cfg = load_config()
            try:
                if flag == "--export-credentials":
                    print(_("credentials exported to %1 — the file holds your passwords: keep it private", export_credentials(cfg, argv[i + 1])))
                else:
                    message = import_credentials(cfg, argv[i + 1]); save_config(cfg); print(message)
            except (OSError, ValueError) as e:
                print(str(e), file=sys.stderr); sys.exit(1)
            sys.exit(0)
