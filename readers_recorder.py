#!/usr/bin/env python3
"""Reader's Recorder — records, imports and above all writes down what was said, with care:
Whisper large-v3 on this computer (faster-whisper), the language found by listening, the text in
paragraphs. The recordings are plain files in a folder, shared with the phone through a WebDAV
folder (kDrive, Nextcloud…) under the names the Reader's Recorder Android app gives them.
One file, PyQt5 + requests + numpy + faster-whisper. MIT licence."""

import json
import locale
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, date, timedelta
from urllib.parse import quote, unquote, urljoin, urlparse

import numpy as np
import requests

if sys.platform == "win32":
    # PyQt5 brings an old Microsoft C++ library (msvcp140.dll); loaded first, it crashes the speech
    # detector's onnxruntime, built for a newer one. Loaded before Qt, onnxruntime finds the newer.
    try:
        import onnxruntime                          # noqa: F401
    except Exception:
        pass

from PyQt5 import QtCore, QtGui, QtMultimedia, QtWidgets

APP = "readers-recorder"
VERSION = "1.0.1"


# ------------------------------------------------------------------------------------------
# The colour themes shared by the Reader's apps: the two inks, then the palettes of the Plume
# keyboard in its order. A theme is a background, a text colour, an accent (what is painted
# "text colour as background" today: the chosen row, the default button, the record row) and
# the text on that accent. In the two inks the accent is the text colour, so they look as before.
# A palette also has tiles: with it, everything that can be clicked (a row, a button, a line
# edit, a menu) is a rounded card in the palette's « key » colour (tile) on its surface (bg),
# « press » under the mouse; the chosen row keeps the accent. The two inks have no tiles: text
# on the page, exactly as before. tile2 is the second tile colour of the phone, kept for the
# day a desktop app needs two depths.
# ------------------------------------------------------------------------------------------

PALETTES = [          # key, bg, fg, accent, on_accent, tile, tile2, press, tiles
    ("DARK", "#000000", "#ffffff", "#ffffff", "#000000", "#000000", "#000000", "#000000", False),
    ("LIGHT", "#ffffff", "#000000", "#000000", "#ffffff", "#ffffff", "#ffffff", "#ffffff", False),
    ("LAVANDE", "#1f1a2e", "#f4efff", "#b8a4ff", "#1f1a2e", "#3b3352", "#2b2540", "#5a4f78", True),
    ("SAUGE", "#d9e0d4", "#1e2a21", "#4c7a5b", "#ffffff", "#f7f9f4", "#b5c2b2", "#b5c2b2", True),
    ("NORDIQUE", "#2e3440", "#eceff4", "#88c0d0", "#2e3440", "#3b4252", "#353b4a", "#4c566a", True),
    ("TERRACOTTA", "#e6d9cc", "#2b211b", "#c25e38", "#ffffff", "#fcf7f1", "#c8b6a5", "#c8b6a5", True),
    ("COQUETTE", "#f3d9dc", "#4a1f2b", "#d2455e", "#ffffff", "#fff7f5", "#e7bfc6", "#e7bfc6", True),
    ("MILITANTE", "#f2eee4", "#121212", "#e8412e", "#ffffff", "#ffffff", "#d8d3c6", "#d8d3c6", True),
    ("TORRIDE", "#1e0d13", "#f8e9e6", "#e02a50", "#fff4f2", "#561a2c", "#34121d", "#7a2a42", True),
    ("NATURE", "#2b2a24", "#f2efe4", "#d19a4e", "#2b2a24", "#3a4733", "#2f3a2b", "#566650", True),
]
DEFAULT_THEME = "LIGHT"     # this app has always opened black on white
THEME_KEYS = [p[0] for p in PALETTES]
# the cycle: the app's own default first, the other ink, then the palettes in order
THEME_CYCLE = [DEFAULT_THEME] + [k for k in THEME_KEYS if k != DEFAULT_THEME]
THEME_LABELS = {"DARK": "white on black", "LIGHT": "black on white", "LAVANDE": "lavender", "SAUGE": "sage",
                "NORDIQUE": "nordic", "TERRACOTTA": "terracotta", "COQUETTE": "coquette", "MILITANTE": "activist",
                "TORRIDE": "sultry", "NATURE": "nature"}


def palette(key):
    """(bg, fg, accent, on_accent, tile, tile2, press, tiles) of a theme; an unknown name gives the default."""
    return next((p[1:] for p in PALETTES if p[0] == key), next(p[1:] for p in PALETTES if p[0] == DEFAULT_THEME))


def next_theme(key):
    return THEME_CYCLE[(THEME_CYCLE.index(key) + 1) % len(THEME_CYCLE)] if key in THEME_CYCLE else DEFAULT_THEME


def theme_of(cfg):
    """The theme a config means: « theme » when it is there, else the old « dark » flag."""
    key = str(cfg.get("theme") or "").upper()
    if key in THEME_KEYS:
        return key
    if "dark" in cfg:
        return "DARK" if cfg.get("dark") else "LIGHT"
    return DEFAULT_THEME


def is_dark(key):
    """Whether a theme's background is dark (what the old « dark » flag said)."""
    bg = palette(key)[0].lstrip("#")
    r, g, b = (int(bg[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b < 128


def rgba(hex_colour, alpha):
    """A CSS rgba() of a hex colour: dims and rules are the text colour, faded."""
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _app_dirs():
    """The settings folder and the recordings' folder, one place per desktop."""
    elsewhere = os.environ.get("READERS_RECORDER_HOME")      # the tests' own place
    if elsewhere:
        return os.path.join(elsewhere, "config"), os.path.join(elsewhere, "data")
    if sys.platform == "win32":
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Readers Recorder")
        return base, base
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/" + APP)
        return base, base
    return (os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), APP),
            os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), APP))


def _steady(act, *args):
    """Windows refuses to move, replace or delete a file that anything still has open — a
    thumbnail being drawn, an antivirus looking at a new file. It is a matter of a moment: asked
    again for a few seconds before it is an error. Elsewhere an open file moves like any other."""
    for attempt in range(40 if sys.platform == "win32" else 1):
        try:
            return act(*args)
        except PermissionError:
            if attempt == (39 if sys.platform == "win32" else 0):
                raise
            time.sleep(0.1)


def move(src, dst):
    return _steady(shutil.move, src, dst)


def replace(src, dst):
    return _steady(os.replace, src, dst)


def remove(path):
    return _steady(os.remove, path)


def remove_tree(path):
    """A folder and what is in it; on Windows, asked again while a file of it is still open."""
    for _attempt in range(40 if sys.platform == "win32" else 1):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.1)


def quiet():
    """For every program started: on Windows, without this, a console window flashes each time."""
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def bundled(*path):
    """A file shipped inside the app; None when it is not there."""
    base = getattr(sys, "_MEIPASS", None)
    p = os.path.join(base, *path) if base else None
    return p if p and os.path.exists(p) else None


def system_locale():
    """"fr_CH": Qt knows it on every desktop; the environment often does not (Windows, an app
    opened from the Finder)."""
    return QtCore.QLocale.system().name() or "en_US"


def said(raw):
    """What a program wrote, whatever the code page it wrote it in (Windows consoles have their own)."""
    for enc in ("utf-8", "oem" if sys.platform == "win32" else "latin-1", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode("utf-8", "replace")


CONFIG_DIR, DATA_DIR = _app_dirs()
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")


# ------------------------------------------------------------------------------------------
# Six languages, the English text as the key: each line gives fr, de, es, pt, ru
# ------------------------------------------------------------------------------------------

_T = {
 "built-in sound card": ("carte son intégrée", "eingebaute Soundkarte", "tarjeta de sonido integrada", "placa de som integrada", "встроенная звуковая карта"),
 "today": ("aujourd'hui", "heute", "hoy", "hoje", "сегодня"),
 "yesterday": ("hier", "gestern", "ayer", "ontem", "вчера"),
 "cannot reach the server": ("serveur injoignable", "Server nicht erreichbar", "no se puede alcanzar el servidor", "não é possível contactar o servidor", "сервер недоступен"),
 "wrong username or password": ("identifiant ou mot de passe incorrect", "Benutzername oder Passwort falsch", "usuario o contraseña incorrectos", "utilizador ou palavra-passe errados", "неверное имя пользователя или пароль"),
 "not a WebDAV folder at this address": ("pas de dossier WebDAV à cette adresse", "kein WebDAV-Ordner unter dieser Adresse", "no hay carpeta WebDAV en esta dirección", "não há pasta WebDAV neste endereço", "по этому адресу нет папки WebDAV"),
 "the server needs a username": ("le serveur demande un identifiant", "der Server braucht einen Benutzernamen", "el servidor necesita un usuario", "o servidor precisa de um utilizador", "серверу нужно имя пользователя"),
 "not a Reader's credentials file": ("ce n'est pas un fichier d'identifiants Reader's", "keine Reader's-Zugangsdatendatei", "no es un archivo de credenciales Reader's", "não é um ficheiro de credenciais Reader's", "это не файл учётных данных Reader's"),
 "credentials imported": ("identifiants importés", "Zugangsdaten importiert", "credenciales importadas", "credenciais importadas", "учётные данные импортированы"),
 "this file holds nothing for %1": ("ce fichier ne contient rien pour %1", "diese Datei enthält nichts für %1", "este archivo no contiene nada para %1", "este ficheiro não contém nada para %1", "в этом файле нет ничего для %1"),
 "server and login taken from %1": ("serveur et identifiants repris de %1", "Server und Anmeldung aus %1 übernommen", "servidor y usuario tomados de %1", "servidor e utilizador retirados de %1", "сервер и логин взяты из %1"),
 "credentials exported to %1 — the file holds your passwords: keep it private": ("identifiants exportés dans %1 — le fichier contient vos mots de passe : gardez-le privé", "Zugangsdaten nach %1 exportiert — die Datei enthält Ihre Passwörter: halten Sie sie privat", "credenciales exportadas a %1 — el archivo contiene sus contraseñas: manténgalo privado", "credenciais exportadas para %1 — o ficheiro contém as suas palavras-passe: mantenha-o privado", "учётные данные экспортированы в %1 — файл содержит ваши пароли: храните его в тайне"),
 "fetching %1": ("téléchargement de %1", "%1 wird geladen", "descargando %1", "a descarregar %1", "загрузка %1"),
 "sending %1": ("envoi de %1", "%1 wird gesendet", "enviando %1", "a enviar %1", "отправка %1"),
 "not a sound file this app knows: %1": ("fichier audio que l'application ne connaît pas : %1", "keine Audiodatei, die die App kennt: %1", "no es un archivo de audio que la aplicación conozca: %1", "não é um ficheiro de áudio que a aplicação conheça: %1", "приложение не знает такой аудиофайл: %1"),
 "this file could not be read as sound": ("impossible de lire ce fichier audio", "diese Audiodatei konnte nicht gelesen werden", "no se pudo leer este archivo de audio", "não foi possível ler este ficheiro de áudio", "не удалось прочитать этот аудиофайл"),
 "not enough memory for this model": ("pas assez de mémoire pour ce modèle", "zu wenig Speicher für dieses Modell", "no hay memoria suficiente para este modelo", "não há memória suficiente para este modelo", "не хватает памяти для этой модели"),
 "careful": ("soigné", "sorgfältig", "cuidado", "cuidado", "тщательная"),
 "quicker": ("plus rapide", "schneller", "más rápido", "mais rápido", "быстрая"),
 "no library for this computer in %1": ("pas de bibliothèque pour cet ordinateur dans %1", "keine Bibliothek für diesen Computer in %1", "no hay biblioteca para este ordenador en %1", "não há biblioteca para este computador em %1", "в %1 нет библиотеки для этого компьютера"),
 "transcription": ("transcription", "Transkription", "transcripción", "transcrição", "расшифровка"),
 "found by listening (recommended)": ("reconnue en écoutant (recommandé)", "beim Zuhören erkannt (empfohlen)", "reconocido al escuchar (recomendado)", "reconhecida ao ouvir (recomendado)", "определяется на слух (рекомендуется)"),
 "found by listening": ("reconnue en écoutant", "beim Zuhören erkannt", "reconocido al escuchar", "reconhecida ao ouvir", "определяется на слух"),
 "%1, found by listening": ("%1, reconnu en écoutant", "%1, beim Zuhören erkannt", "%1, reconocido al escuchar", "%1, reconhecido ao ouvir", "%1, определён на слух"),
 "language spoken": ("langue parlée", "gesprochene Sprache", "idioma hablado", "língua falada", "язык речи"),
 "names and rare words, separated by commas": ("noms et mots rares, séparés par des virgules", "Namen und seltene Wörter, durch Kommas getrennt", "nombres y palabras raras, separados por comas", "nomes e palavras raras, separados por vírgulas", "имена и редкие слова через запятую"),
 "words to spell right": ("mots à bien orthographier", "Wörter, die richtig geschrieben werden sollen", "palabras que hay que escribir bien", "palavras a escrever bem", "слова, которые надо писать верно"),
 "People's names, places, technical words: told to Whisper before it listens, they come out spelt as you wrote them.": (
    "Noms de personnes, lieux, mots techniques : indiqués à Whisper avant qu'il écoute, ils ressortent écrits comme vous les avez écrits.",
    "Personennamen, Orte, Fachwörter: Whisper erfährt sie, bevor es zuhört, und schreibt sie so, wie Sie sie geschrieben haben.",
    "Nombres de personas, lugares, palabras técnicas: Whisper los conoce antes de escuchar, y salen escritos como usted los escribió.",
    "Nomes de pessoas, lugares, palavras técnicas: o Whisper fica a conhecê-los antes de ouvir, e saem escritos como os escreveu.",
    "Имена людей, названия мест, специальные слова: Whisper узнаёт их до прослушивания и пишет так, как написали вы."),
 "transcribe by itself what is recorded or imported here": ("transcrire automatiquement ce qui est enregistré ou importé ici", "von selbst transkribieren, was hier aufgenommen oder importiert wird", "transcribir automáticamente lo que se graba o se importa aquí", "transcrever automaticamente o que é gravado ou importado aqui", "сразу расшифровывать то, что записано или импортировано здесь"),
 "and the recordings that arrive from the phone without their text": ("et les enregistrements arrivés du téléphone sans leur texte", "und die Aufnahmen, die ohne Text vom Telefon kommen", "y las grabaciones que llegan del teléfono sin su texto", "e as gravações que chegam do telemóvel sem o texto", "и записи, пришедшие с телефона без текста"),
 "recording": ("enregistrement", "Aufnahme", "grabación", "gravação", "запись"),
 "the system's microphone": ("le microphone du système", "das Mikrofon des Systems", "el micrófono del sistema", "o microfone do sistema", "микрофон системы"),
 "microphone": ("microphone", "Mikrofon", "micrófono", "microfone", "микрофон"),
 "where the recordings are": ("où sont les enregistrements", "wo die Aufnahmen liegen", "dónde están las grabaciones", "onde estão as gravações", "где лежат записи"),
 "folder on this computer": ("dossier sur cet ordinateur", "Ordner auf diesem Computer", "carpeta en este ordenador", "pasta neste computador", "папка на этом компьютере"),
 "A cloud folder shares the recordings with your phone: the same server, folder and login as in Reader's Recorder on Android. kDrive: the number in the kDrive web address is enough as the server; your Infomaniak login, and an application password if two-factor authentication is on. Nextcloud and any WebDAV server work the same way. Empty: the recordings stay on this computer.": (
    "Un dossier cloud partage les enregistrements avec votre téléphone : le même serveur, le même dossier et les mêmes identifiants que dans Reader's Recorder sur Android. kDrive : le nombre dans l'adresse web de kDrive suffit comme serveur ; votre identifiant Infomaniak et un mot de passe d'application si la double authentification est active. Nextcloud et tout serveur WebDAV fonctionnent de la même façon. Vide : les enregistrements restent sur cet ordinateur.",
    "Ein Cloud-Ordner teilt die Aufnahmen mit Ihrem Telefon: derselbe Server, Ordner und Login wie in Reader's Recorder auf Android. kDrive: als Server genügt die Zahl in der kDrive-Webadresse; Ihr Infomaniak-Login und bei Zwei-Faktor-Anmeldung ein App-Passwort. Nextcloud und jeder WebDAV-Server funktionieren genauso. Leer: die Aufnahmen bleiben auf diesem Computer.",
    "Una carpeta en la nube comparte las grabaciones con su teléfono: el mismo servidor, carpeta y usuario que en Reader's Recorder en Android. kDrive: como servidor basta el número de la dirección web de kDrive; su usuario de Infomaniak y una contraseña de aplicación si tiene la verificación en dos pasos. Nextcloud y cualquier servidor WebDAV funcionan igual. Vacío: las grabaciones se quedan en este ordenador.",
    "Uma pasta na nuvem partilha as gravações com o seu telemóvel: o mesmo servidor, pasta e utilizador que no Reader's Recorder no Android. kDrive: como servidor basta o número no endereço web do kDrive; o seu utilizador Infomaniak e uma palavra-passe de aplicação se tiver a verificação em dois passos. O Nextcloud e qualquer servidor WebDAV funcionam da mesma forma. Vazio: as gravações ficam neste computador.",
    "Облачная папка делит записи с вашим телефоном: тот же сервер, папка и логин, что в Reader's Recorder на Android. kDrive: в качестве сервера достаточно числа из веб-адреса kDrive; ваш логин Infomaniak и пароль приложения при двухфакторной аутентификации. Nextcloud и любой WebDAV-сервер работают так же. Пусто: записи остаются на этом компьютере."),
 "server": ("serveur", "Server", "servidor", "servidor", "сервер"),
 "username": ("identifiant", "Benutzername", "usuario", "utilizador", "имя пользователя"),
 "password": ("mot de passe", "Passwort", "contraseña", "palavra-passe", "пароль"),
 "folder on the server": ("dossier sur le serveur", "Ordner auf dem Server", "carpeta en el servidor", "pasta no servidor", "папка на сервере"),
 "look": ("aspect", "Aussehen", "aspecto", "aspeto", "вид"),
 "colours": ("couleurs", "Farben", "colores", "cores", "цвета"),
 "text size": ("taille du texte", "Textgrösse", "tamaño del texto", "tamanho do texto", "размер текста"),
 "cancel": ("annuler", "abbrechen", "cancelar", "cancelar", "отмена"),
 "save": ("enregistrer", "speichern", "guardar", "guardar", "сохранить"),
 "no microphone found": ("aucun microphone trouvé", "kein Mikrofon gefunden", "ningún micrófono encontrado", "nenhum microfone encontrado", "микрофон не найден"),
 "the microphone could not be opened": ("le microphone n'a pas pu être ouvert", "das Mikrofon liess sich nicht öffnen", "no se pudo abrir el micrófono", "não foi possível abrir o microfone", "не удалось открыть микрофон"),
 "this microphone gives a sound the app cannot take": ("ce microphone donne un son que l'application ne sait pas prendre", "dieses Mikrofon liefert einen Ton, den die App nicht verarbeiten kann", "este micrófono da un sonido que la aplicación no puede usar", "este microfone dá um som que a aplicação não consegue usar", "приложение не может принять звук этого микрофона"),
 "stopped": ("arrêté", "gestoppt", "detenido", "parado", "остановлено"),
 "choose…": ("choisir…", "wählen…", "elegir…", "escolher…", "выбрать…"),
 "import credentials…": ("importer les identifiants…", "Zugangsdaten importieren…", "importar credenciales…", "importar credenciais…", "импортировать учётные данные…"),
 "export credentials…": ("exporter les identifiants…", "Zugangsdaten exportieren…", "exportar credenciales…", "exportar credenciais…", "экспортировать учётные данные…"),
 "On a Mac the processor transcribes: count about the recording's own length for the careful model on a recent Mac.": (
    "Sur un Mac, c'est le processeur qui transcrit : comptez à peu près la durée de l'enregistrement pour le modèle soigné sur un Mac récent.",
    "Auf einem Mac transkribiert der Prozessor: rechnen Sie beim sorgfältigen Modell auf einem neueren Mac etwa mit der Dauer der Aufnahme.",
    "En un Mac transcribe el procesador: cuente más o menos la duración de la grabación para el modelo cuidado en un Mac reciente.",
    "Num Mac é o processador que transcreve: conte mais ou menos com a duração da gravação para o modelo cuidado num Mac recente.",
    "На Mac расшифровывает процессор: на недавнем Mac тщательной модели нужно примерно столько времени, сколько длится запись."),
 "careful — Whisper large-v3, the most accurate (recommended)": ("soigné — Whisper large-v3, le plus précis (recommandé)", "sorgfältig — Whisper large-v3, das genaueste (empfohlen)", "cuidado — Whisper large-v3, el más preciso (recomendado)", "cuidado — Whisper large-v3, o mais exato (recomendado)", "тщательная — Whisper large-v3, самая точная (рекомендуется)"),
 "quicker — large-v3 turbo, a little less accurate, about four times faster": ("plus rapide — large-v3 turbo, un peu moins précis, environ quatre fois plus rapide", "schneller — large-v3 turbo, etwas weniger genau, etwa viermal so schnell", "más rápido — large-v3 turbo, un poco menos preciso, unas cuatro veces más rápido", "mais rápido — large-v3 turbo, um pouco menos exato, cerca de quatro vezes mais rápido", "быстрая — large-v3 turbo, чуть менее точная, примерно вчетверо быстрее"),
 "fetching… %1 %": ("téléchargement… %1 %", "wird geladen… %1 %", "descargando… %1 %", "a descarregar… %1 %", "загрузка… %1 %"),
 "fetching the model… %1 %": ("téléchargement du modèle… %1 %", "Modell wird geladen… %1 %", "descargando el modelo… %1 %", "a descarregar o modelo… %1 %", "загрузка модели… %1 %"),
 "stop": ("arrêter", "Stopp", "parar", "parar", "стоп"),
 "graphics card: fetching what it needs… %1 %": ("carte graphique : téléchargement du nécessaire… %1 %", "Grafikkarte: das Nötige wird geladen… %1 %", "tarjeta gráfica: descargando lo necesario… %1 %", "placa gráfica: a descarregar o necessário… %1 %", "видеокарта: загрузка необходимого… %1 %"),
 "to fetch: %1": ("à télécharger : %1", "noch zu laden: %1", "por descargar: %1", "por descarregar: %1", "нужно скачать: %1"),
 "fetch": ("télécharger", "herunterladen", "descargar", "descarregar", "скачать"),
 "No NVIDIA graphics card here: the processor transcribes. Count about the recording's own length for the careful model, a quarter of it for the quicker one.": (
    "Pas de carte graphique NVIDIA ici : c'est le processeur qui transcrit. Comptez à peu près la durée de l'enregistrement pour le modèle soigné, un quart de cette durée pour le plus rapide.",
    "Hier gibt es keine NVIDIA-Grafikkarte: der Prozessor transkribiert. Rechnen Sie beim sorgfältigen Modell etwa mit der Dauer der Aufnahme, beim schnelleren mit einem Viertel davon.",
    "Aquí no hay tarjeta gráfica NVIDIA: transcribe el procesador. Cuente más o menos la duración de la grabación para el modelo cuidado, y una cuarta parte para el más rápido.",
    "Não há placa gráfica NVIDIA aqui: é o processador que transcreve. Conte mais ou menos com a duração da gravação para o modelo cuidado, e um quarto dela para o mais rápido.",
    "Здесь нет видеокарты NVIDIA: расшифровывает процессор. Тщательной модели нужно примерно столько времени, сколько длится запись, быстрой — четверть этого."),
 "the engine stopped": ("le moteur s'est arrêté", "der Motor ist stehen geblieben", "el motor se detuvo", "o motor parou", "движок остановился"),
 "installed · %1": ("installé · %1", "installiert · %1", "instalado · %1", "instalado · %1", "установлена · %1"),
 "installed (shared with other programs)": ("installé (partagé avec d'autres programmes)", "installiert (mit anderen Programmen geteilt)", "instalado (compartido con otros programas)", "instalado (partilhado com outros programas)", "установлена (общая с другими программами)"),
 "delete": ("supprimer", "löschen", "eliminar", "eliminar", "удалить"),
 "graphics card: %1 — it transcribes ten to thirty times faster, once two NVIDIA libraries are here (about 1.3 GB, fetched from pypi.org)": (
    "carte graphique : %1 — elle transcrit dix à trente fois plus vite, une fois deux bibliothèques NVIDIA installées (environ 1,3 Go, téléchargées depuis pypi.org)",
    "Grafikkarte: %1 — sie transkribiert zehn- bis dreissigmal schneller, sobald zwei NVIDIA-Bibliotheken da sind (etwa 1,3 GB, von pypi.org geladen)",
    "tarjeta gráfica: %1 — transcribe de diez a treinta veces más rápido, una vez que estén aquí dos bibliotecas de NVIDIA (unos 1,3 GB, descargados de pypi.org)",
    "placa gráfica: %1 — transcreve dez a trinta vezes mais depressa, assim que cá estiverem duas bibliotecas NVIDIA (cerca de 1,3 GB, descarregados de pypi.org)",
    "видеокарта: %1 — расшифровывает в десять–тридцать раз быстрее, когда установлены две библиотеки NVIDIA (около 1,3 ГБ, загружаются с pypi.org)"),
 "graphics card: %1 — used for transcribing": ("carte graphique : %1 — utilisée pour transcrire", "Grafikkarte: %1 — wird zum Transkribieren benutzt", "tarjeta gráfica: %1 — se usa para transcribir", "placa gráfica: %1 — usada para transcrever", "видеокарта: %1 — используется для расшифровки"),
 "graphics card: %1 — it refused the last time, the processor took over (%2)": ("carte graphique : %1 — elle a refusé la dernière fois, le processeur a pris le relais (%2)", "Grafikkarte: %1 — sie hat beim letzten Mal versagt, der Prozessor ist eingesprungen (%2)", "tarjeta gráfica: %1 — la última vez se negó, el procesador tomó el relevo (%2)", "placa gráfica: %1 — recusou da última vez, o processador tomou o lugar dela (%2)", "видеокарта: %1 — в прошлый раз отказала, её заменил процессор (%2)"),
 "the graphics card's libraries were not fetched: %1": ("les bibliothèques de la carte graphique n'ont pas été téléchargées : %1", "die Bibliotheken der Grafikkarte wurden nicht geladen: %1", "no se descargaron las bibliotecas de la tarjeta gráfica: %1", "as bibliotecas da placa gráfica não foram descarregadas: %1", "библиотеки видеокарты не загружены: %1"),
 "graphics card": ("carte graphique", "Grafikkarte", "tarjeta gráfica", "placa gráfica", "видеокарта"),
 "processor": ("processeur", "Prozessor", "procesador", "processador", "процессор"),
 "find": ("chercher", "suchen", "buscar", "procurar", "найти"),
 "find in titles and in what was said": ("chercher dans les titres et dans ce qui a été dit", "in Titeln und im Gesagten suchen", "buscar en los títulos y en lo que se dijo", "procurar nos títulos e no que foi dito", "поиск по названиям и по сказанному"),
 "bring in a sound file…": ("importer un fichier audio…", "Audiodatei importieren…", "importar un archivo de audio…", "importar um ficheiro de áudio…", "импортировать аудиофайл…"),
 "settings (Ctrl+,)": ("réglages (Ctrl+,)", "Einstellungen (Strg+,)", "ajustes (Ctrl+,)", "definições (Ctrl+,)", "настройки (Ctrl+,)"),
 "give this recording a title": ("donner un titre à cet enregistrement", "dieser Aufnahme einen Titel geben", "poner un título a esta grabación", "dar um título a esta gravação", "дать записи название"),
 "the title can be changed once the transcription is done": ("le titre pourra être changé une fois la transcription terminée", "der Titel lässt sich ändern, sobald die Transkription fertig ist", "el título se podrá cambiar cuando termine la transcripción", "o título pode ser mudado quando a transcrição acabar", "название можно изменить, когда расшифровка закончится"),
 "play, pause (space)": ("lecture, pause (espace)", "abspielen, Pause (Leertaste)", "reproducir, pausa (espacio)", "reproduzir, pausa (espaço)", "воспроизведение, пауза (пробел)"),
 "copy the text": ("copier le texte", "Text kopieren", "copiar el texto", "copiar o texto", "копировать текст"),
 "text copied": ("texte copié", "Text kopiert", "texto copiado", "texto copiado", "текст скопирован"),
 "save a copy…": ("enregistrer une copie…", "Kopie speichern…", "guardar una copia…", "guardar uma cópia…", "сохранить копию…"),
 "the sound (%1)": ("le son (%1)", "der Ton (%1)", "el audio (%1)", "o áudio (%1)", "звук (%1)"),
 "the text (.txt)": ("le texte (.txt)", "der Text (.txt)", "el texto (.txt)", "o texto (.txt)", "текст (.txt)"),
 "saved: %1": ("enregistré : %1", "gespeichert: %1", "guardado: %1", "guardado: %1", "сохранено: %1"),
 "%1 recording(s) recovered from an interrupted session": ("%1 enregistrement(s) récupéré(s) après une session interrompue", "%1 Aufnahme(n) aus einer unterbrochenen Sitzung gerettet", "%1 grabación(es) recuperada(s) de una sesión interrumpida", "%1 gravação(ões) recuperada(s) de uma sessão interrompida", "восстановлено записей после прерванного сеанса: %1"),
 "being transcribed… %1 %": ("transcription en cours… %1 %", "wird transkribiert… %1 %", "transcribiéndose… %1 %", "a ser transcrita… %1 %", "расшифровывается… %1 %"),
 "transcribing… %1 %": ("transcription… %1 %", "transkribiert… %1 %", "transcribiendo… %1 %", "a transcrever… %1 %", "расшифровка… %1 %"),
 "waiting to be transcribed": ("en attente de transcription", "wartet auf die Transkription", "en espera de transcripción", "à espera de transcrição", "ждёт расшифровки"),
 "%1 waiting": ("%1 en attente", "%1 warten", "%1 en espera", "%1 à espera", "в очереди: %1"),
 "another computer is transcribing it": ("un autre ordinateur le transcrit", "ein anderer Computer transkribiert sie", "otro ordenador la está transcribiendo", "outro computador está a transcrevê-la", "её расшифровывает другой компьютер"),
 "not transcribed": ("pas transcrit", "nicht transkribiert", "sin transcribir", "não transcrita", "не расшифровано"),
 "not transcribed: %1": ("pas transcrit : %1", "nicht transkribiert: %1", "sin transcribir: %1", "não transcrita: %1", "не расшифровано: %1"),
 "transcribed": ("transcrit", "transkribiert", "transcrita", "transcrita", "расшифровано"),
 "transcribed here (%1)": ("transcrit ici (%1)", "hier transkribiert (%1)", "transcrita aquí (%1)", "transcrita aqui (%1)", "расшифровано здесь (%1)"),
 "transcribed by a computer": ("transcrit par un ordinateur", "von einem Computer transkribiert", "transcrita por un ordenador", "transcrita por um computador", "расшифровано компьютером"),
 "transcribed by the phone": ("transcrit par le téléphone", "vom Telefon transkribiert", "transcrita por el teléfono", "transcrita pelo telemóvel", "расшифровано телефоном"),
 "sound only": ("son seul", "nur Ton", "solo audio", "só áudio", "только звук"),
 "What is said, transcribed with care": ("Ce qui est dit, transcrit avec soin", "Was gesagt wird, sorgfältig transkribiert", "Lo que se dice, transcrito con cuidado", "O que é dito, transcrito com cuidado", "Сказанное, тщательно расшифрованное"),
 "Record with « record », or drop a sound file on this window. What was said is transcribed on this computer by Whisper large-v3, the language found by listening; nothing leaves this computer. A cloud folder in the settings shares the recordings with Reader's Recorder on your phone.": (
    "Enregistrez avec « enregistrer », ou déposez un fichier audio sur cette fenêtre. Ce qui a été dit est transcrit sur cet ordinateur par Whisper large-v3, la langue étant reconnue en écoutant ; rien ne quitte cet ordinateur. Un dossier cloud, dans les réglages, partage les enregistrements avec Reader's Recorder sur votre téléphone.",
    "Nehmen Sie mit « aufnehmen » auf, oder ziehen Sie eine Audiodatei auf dieses Fenster. Das Gesagte wird auf diesem Computer von Whisper large-v3 transkribiert, die Sprache wird beim Zuhören erkannt; nichts verlässt diesen Computer. Ein Cloud-Ordner in den Einstellungen teilt die Aufnahmen mit Reader's Recorder auf Ihrem Telefon.",
    "Grabe con « grabar », o suelte un archivo de audio en esta ventana. Lo que se dijo se transcribe en este ordenador con Whisper large-v3, y el idioma se reconoce al escuchar; nada sale de este ordenador. Una carpeta en la nube, en los ajustes, comparte las grabaciones con Reader's Recorder en su teléfono.",
    "Grave com « gravar », ou largue um ficheiro de áudio nesta janela. O que foi dito é transcrito neste computador pelo Whisper large-v3, e a língua é reconhecida ao ouvir; nada sai deste computador. Uma pasta na nuvem, nas definições, partilha as gravações com o Reader's Recorder no seu telemóvel.",
    "Записывайте кнопкой « записать » или перетащите аудиофайл в это окно. Сказанное расшифровывает на этом компьютере Whisper large-v3, язык определяется на слух; ничто не покидает этот компьютер. Облачная папка в настройках делит записи с Reader's Recorder на вашем телефоне."),
 "No recording yet. « record » below starts one; a sound file dropped on this window is brought in and transcribed.": (
    "Pas encore d'enregistrement. « enregistrer », ci-dessous, en commence un ; un fichier audio déposé sur cette fenêtre est importé et transcrit.",
    "Noch keine Aufnahme. « aufnehmen » unten beginnt eine; eine Audiodatei, die auf dieses Fenster gezogen wird, wird importiert und transkribiert.",
    "Todavía no hay grabaciones. « grabar », abajo, empieza una; un archivo de audio soltado en esta ventana se importa y se transcribe.",
    "Ainda não há gravações. « gravar », em baixo, começa uma; um ficheiro de áudio largado nesta janela é importado e transcrito.",
    "Записей пока нет. « записать » внизу начинает запись; аудиофайл, перетащенный в это окно, импортируется и расшифровывается."),
 "recording — the window can be left behind other windows": ("enregistrement en cours — la fenêtre peut rester derrière les autres", "Aufnahme läuft — das Fenster darf hinter anderen Fenstern liegen", "grabando — la ventana puede quedar detrás de otras", "a gravar — a janela pode ficar atrás das outras", "идёт запись — окно можно оставить позади других"),
 "recording…": ("enregistrement…", "Aufnahme läuft…", "grabando…", "a gravar…", "запись…"),
 "putting the recording away…": ("rangement de l'enregistrement…", "Aufnahme wird abgelegt…", "guardando la grabación…", "a arrumar a gravação…", "запись сохраняется…"),
 "the recording could not be put away: %1 — its raw sound is kept and will be recovered": ("l'enregistrement n'a pas pu être rangé : %1 — le son brut est gardé et sera récupéré", "die Aufnahme konnte nicht abgelegt werden: %1 — der rohe Ton bleibt erhalten und wird gerettet", "no se pudo guardar la grabación: %1 — el audio en bruto se conserva y se recuperará", "não foi possível arrumar a gravação: %1 — o áudio em bruto fica guardado e será recuperado", "запись не удалось сохранить: %1 — исходный звук сохранён и будет восстановлен"),
 "not brought in: %1": ("pas importé : %1", "nicht importiert: %1", "no importado: %1", "não importado: %1", "не импортировано: %1"),
 "Which language is spoken?": ("Quelle langue est parlée ?", "Welche Sprache wird gesprochen?", "¿Qué idioma se habla?", "Que língua é falada?", "На каком языке говорят?"),
 "another language": ("une autre langue", "eine andere Sprache", "otro idioma", "outra língua", "другой язык"),
 "as transcribed now": ("transcription actuelle", "wie jetzt transkribiert", "transcripción actual", "transcrição atual", "как расшифровано сейчас"),
 "the model was not fetched: %1 — what came down is kept, « transcribe » carries on": ("le modèle n'a pas été téléchargé : %1 — ce qui est arrivé est gardé, « transcrire » reprend", "das Modell wurde nicht geladen: %1 — was schon da ist, bleibt, « transkribieren » macht weiter", "no se descargó el modelo: %1 — lo que llegó se conserva, « transcribir » continúa", "o modelo não foi descarregado: %1 — o que chegou fica guardado, « transcrever » continua", "модель не загружена: %1 — загруженное сохранено, « расшифровать » продолжит"),
 "here and in the cloud folder": ("ici et dans le dossier cloud", "hier und im Cloud-Ordner", "aquí y en la carpeta en la nube", "aqui e na pasta na nuvem", "здесь и в облачной папке"),
 "for good": ("définitivement", "endgültig", "para siempre", "de vez", "навсегда"),
 "Delete « %1 » %2?": ("Supprimer « %1 » %2 ?", "« %1 » %2 löschen?", "¿Eliminar « %1 » %2?", "Eliminar « %1 » %2?", "Удалить « %1 » %2?"),
 "keep": ("garder", "behalten", "conservar", "manter", "оставить"),
 "in step with the cloud folder, %1": ("à jour avec le dossier cloud, %1", "auf dem Stand des Cloud-Ordners, %1", "al día con la carpeta en la nube, %1", "em dia com a pasta na nuvem, %1", "совпадает с облачной папкой, %1"),
 "not in step: %1": ("pas à jour : %1", "nicht auf dem Stand: %1", "no está al día: %1", "não está em dia: %1", "не синхронизировано: %1"),
 "cloud folder set": ("dossier cloud configuré", "Cloud-Ordner eingerichtet", "carpeta en la nube configurada", "pasta na nuvem configurada", "облачная папка настроена"),
 "click: sync now": ("clic : synchroniser maintenant", "Klick: jetzt synchronisieren", "clic: sincronizar ahora", "clique: sincronizar agora", "щелчок: синхронизировать сейчас"),
 "syncing…": ("synchronisation…", "synchronisiert…", "sincronizando…", "a sincronizar…", "синхронизация…"),
 "on this computer only": ("sur cet ordinateur seulement", "nur auf diesem Computer", "solo en este ordenador", "só neste computador", "только на этом компьютере"),
 "the cleaned copy plays": ("lecture de la copie nettoyée", "die bereinigte Kopie wird abgespielt", "se reproduce la copia limpia", "é reproduzida a cópia limpa", "воспроизводится очищенная копия"),
 "No transcript yet for this recording.": ("Pas encore de transcription pour cet enregistrement.", "Noch kein Transkript für diese Aufnahme.", "Todavía no hay transcripción de esta grabación.", "Ainda não há transcrição desta gravação.", "У этой записи пока нет расшифровки."),
 "stop transcribing": ("arrêter la transcription", "Transkription stoppen", "parar la transcripción", "parar a transcrição", "остановить расшифровку"),
 "transcribe again…": ("transcrire à nouveau…", "noch einmal transkribieren…", "transcribir de nuevo…", "transcrever de novo…", "расшифровать заново…"),
 "transcribe": ("transcrire", "transkribieren", "transcribir", "transcrever", "расшифровать"),
 "this recording cannot be played: %1": ("cet enregistrement ne peut pas être lu : %1", "diese Aufnahme lässt sich nicht abspielen: %1", "esta grabación no se puede reproducir: %1", "esta gravação não pode ser reproduzida: %1", "эту запись не удаётся воспроизвести: %1"),
 "pause": ("pause", "Pause", "pausa", "pausa", "пауза"),
 "paused": ("en pause", "pausiert", "en pausa", "em pausa", "на паузе"),
 "carry on": ("reprendre", "weiter", "reanudar", "retomar", "продолжить"),
 "record": ("enregistrer", "aufnehmen", "grabar", "gravar", "записать"),
 "too short to keep": ("trop court pour être gardé", "zu kurz zum Behalten", "demasiado corta para conservarla", "demasiado curta para a manter", "слишком коротко, не сохранено"),
 "sound files": ("fichiers audio", "Audiodateien", "archivos de audio", "ficheiros de áudio", "аудиофайлы"),
 "nothing found": ("rien trouvé", "nichts gefunden", "no se encontró nada", "nada encontrado", "ничего не найдено"),
 "the setting said %1, the recording speaks %2": ("le réglage disait %1, l'enregistrement parle %2", "eingestellt war %1, die Aufnahme spricht %2", "el ajuste decía %1, la grabación habla %2", "a definição dizia %1, a gravação fala %2", "в настройках: %1, в записи слышен: %2"),
 "Transcribing needs the Whisper model « %1 » (%2), fetched once from huggingface.co and kept on this computer. Fetch it now?": (
    "La transcription a besoin du modèle Whisper « %1 » (%2), téléchargé une fois depuis huggingface.co et gardé sur cet ordinateur. Le télécharger maintenant ?",
    "Zum Transkribieren braucht es das Whisper-Modell « %1 » (%2), das einmal von huggingface.co geladen wird und auf diesem Computer bleibt. Jetzt herunterladen?",
    "Para transcribir hace falta el modelo Whisper « %1 » (%2), que se descarga una vez de huggingface.co y se queda en este ordenador. ¿Descargarlo ahora?",
    "Para transcrever é preciso o modelo Whisper « %1 » (%2), descarregado uma vez de huggingface.co e guardado neste computador. Descarregá-lo agora?",
    "Для расшифровки нужна модель Whisper « %1 » (%2): она загружается один раз с huggingface.co и остаётся на этом компьютере. Скачать сейчас?"),
 "not now": ("pas maintenant", "nicht jetzt", "ahora no", "agora não", "не сейчас"),
 "no speech heard": ("aucune parole entendue", "keine Sprache gehört", "no se oyó ninguna voz", "nenhuma fala ouvida", "речь не услышана"),
 "listening for the language…": ("écoute de la langue…", "Sprache wird herausgehört…", "escuchando el idioma…", "a ouvir a língua…", "определение языка на слух…"),
 "starting the engine…": ("démarrage du moteur…", "Motor wird gestartet…", "arrancando el motor…", "a arrancar o motor…", "запуск движка…"),
 "the main points": ("les points principaux", "die wichtigsten Punkte", "los puntos principales", "os pontos principais", "основные мысли"),
 "an error — see errors.log": ("erreur — voir errors.log", "Fehler — siehe errors.log", "error — ver errors.log", "erro — ver errors.log", "ошибка — см. errors.log"),
 "black on white": ("noir sur blanc", "schwarz auf weiss", "negro sobre blanco", "preto sobre branco", "чёрное на белом"),
 "white on black": ("blanc sur noir", "weiss auf schwarz", "blanco sobre negro", "branco sobre preto", "белое на чёрном"),
 "lavender": ("lavande", "Lavendel", "lavanda", "lavanda", "лаванда"),
 "sage": ("sauge", "Salbei", "salvia", "sálvia", "шалфей"),
 "nordic": ("nordique", "nordisch", "nórdico", "nórdico", "северный"),
 "terracotta": ("terracotta", "Terrakotta", "terracota", "terracota", "терракота"),
 "coquette": ("coquette", "kokett", "coqueta", "coquete", "кокетка"),
 "activist": ("militante", "kämpferisch", "militante", "militante", "активистка"),
 "sultry": ("torride", "glühend", "tórrido", "tórrido", "знойный"),
 "nature": ("nature", "Natur", "naturaleza", "natureza", "природа"),
}

_TR = {lang: {k: v[i] for k, v in _T.items()} for i, lang in enumerate(("fr", "de", "es", "pt", "ru"))}


def _lang():
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var)
        if v and not v.upper().startswith(("C.", "POSIX")) and v.upper() != "C":      # « C » is no language
            return v[:2].lower()
    return system_locale()[:2].lower()


_LANG = _lang()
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
