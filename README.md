# Reader's Recorder (desktop)

> **What it was tried on**: Linux, with an NVIDIA graphics card and on the processor alone —
> recording, playing, bringing files in, and transcribing French, English and German. The Windows
> and macOS builds pass the same tests on GitHub's machines, which have neither a microphone nor
> the 3 GB model: no recording has been made and no real transcription run on them yet. If yours
> misbehaves, [say so](https://github.com/funkypitt/readers-recorder-desktop/issues).

Record, or drop a sound file on the window: what was said is transcribed **on this computer**,
with care — Whisper large-v3, the language found by listening, the text in paragraphs. The
recordings are plain files in a folder, shared if you wish with
[Reader's Recorder](https://github.com/funkypitt/readers-recorder) on the phone through your own
WebDAV folder (kDrive, Nextcloud…). Black and white, no account with the app, nothing leaves your
computer except to that folder.

## Key points

- **One button**: « record » (Ctrl+N), then « stop ». The recording is put away as an `.m4a`
  (AAC, as the phone records), opened, and transcribed by itself. While it records, the sound is
  written to the disk as it comes: a crash or a power cut loses nothing, the recording is
  recovered at the next start.
- **Sound files too**: drop them on the window or Ctrl+O (m4a, mp3, wav, flac, ogg, opus, mp4,
  webm…). Each comes in under its own name and date, and is transcribed like a recording.
- **Transcription aimed at accuracy**, not speed:
  - the full **Whisper large-v3** model (« careful », 3.1 GB), read with a beam of five; a
    « quicker » one (large-v3 turbo, 1.6 GB) for a computer that would take too long;
  - **the language is found by listening** to the passages where there is the most speech, not to
    the first thirty seconds — a wrong language comes back as a fluent translation; a language
    set by hand gives way when the recording plainly speaks another, and the app says so;
  - **only what a speech detector hears is read**, and each passage is read for itself: silences
    and noise are not turned into sentences nobody said, and one bad passage cannot drag the
    next ones into repeating it (measured: [docs/NOTES.md](docs/NOTES.md));
  - **the words you give are spelt right**: names of people and places, technical words, typed
    once in the settings, are told to Whisper before it listens;
  - the original recording is what is read, never a cleaned copy.
- **Nothing is fetched by itself.** The first transcription asks before fetching the model, once,
  from huggingface.co; a model another program already fetched is used where it is. The settings
  show what is installed and delete it.
- **With an NVIDIA graphics card** (Linux, Windows) transcribing is ten to thirty times faster: an
  hour in two to four minutes. It needs two NVIDIA libraries (cuBLAS, cuDNN): found where other
  programs left them, or fetched from the settings (1.3 GB to fetch, 2 GB on the disk, from pypi.org). Without a card —
  and on a Mac — the processor does the work: about a third of the recording's length on a strong
  desktop, about its whole length on a laptop, for the careful model.
- **A recording's page**: its title (a field: click, type, Enter — blank goes back to the
  automatic one, the first words said), when and how long, who transcribed it and in which
  language; `−5 s`, play, `+10 s` and a line to click anywhere; the text, which can be selected;
  « transcribe again… » asks which language is spoken; « copy the text », « save a copy… »
  (the sound or the text), « delete ».
- **The phone's folder**: enter the same WebDAV server as on the phone (for kDrive the number in
  its web address is enough) and both see the same recordings. What the phone recorded comes
  down with its text, its cleaned listening copy and its main points; what is recorded or
  transcribed here goes up. Renaming and deleting travel both ways; a file deleted elsewhere is
  set aside here for thirty days rather than destroyed. The settings can have the recordings
  the phone sends without their text transcribed here by themselves.
- Ctrl+F finds in titles and in what was said; space plays and pauses; F2 goes to the title;
  Delete deletes; F5 syncs; Ctrl+T moves to the next colour theme (black on white, white on black,
  then the Plume keyboard's palettes); Ctrl+= and Ctrl+- change the size; Ctrl+, opens the settings.
- English, French, German, Spanish, Portuguese and Russian, following the system language.

More detail: [docs/NOTES.md](docs/NOTES.md).

## Install

Each release carries four files; every one holds all the app needs (Python, Qt, FFmpeg,
CTranslate2) — only the Whisper model is fetched later, when you ask for a transcription.

- **Linux** (Debian, Ubuntu 22.04 or later, and their kin; 64-bit Intel/AMD):
  `sudo apt install ./readers-recorder_<version>_amd64.deb`
- **Windows** (10 or later, 64-bit): `readers-recorder_<version>_windows_x64_setup.exe`. It is not
  signed: SmartScreen says « Windows protected your PC » — *More info* › *Run anyway*.
- **macOS** (14 or later): `…_macos_apple-silicon.dmg` (M1 and later) or `…_macos_intel.dmg`; drag the app to
  Applications. It is not signed by a paid Apple account: the first opening is refused — open
  *System Settings* › *Privacy & Security* and press *Open Anyway*. The Mac then asks once
  whether the app may use the microphone.

From the source: `pip install -r requirements.txt`, then `python readers_recorder.py`.

## Licence

MIT. The app carries [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and
[CTranslate2](https://github.com/OpenNMT/CTranslate2) (MIT), [PyAV](https://github.com/PyAV-Org/PyAV)
with FFmpeg (LGPL/GPL builds as PyAV ships them), Silero VAD (MIT), Qt 5 through PyQt5 (GPL v3),
and the Roboto font (Apache 2.0). Whisper large-v3 is OpenAI's model (MIT), converted by
Systran; the turbo conversion is mobiuslabsgmbh's.
