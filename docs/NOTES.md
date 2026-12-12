# Reader's Recorder (desktop) — notes

Reference material moved out of the README: how the app is made, what was measured before the
transcription settings were chosen, what is tested and what is not.

## How it is made

One file, `readers_recorder.py`, glued from `parts/*.py` by `./build.sh` — edit the parts, never
the glued file (the builds check that the two agree).

| part | what is in it |
|---|---|
| `00_head.py` | the colour themes shared by the Reader's apps, where the settings and recordings live per system |
| `05_languages.py` | six languages, the English text as the key (`tools/keys.py` lists what is missing) |
| `10_core.py` | the phone's naming, the folder of recordings (`Store`), WebDAV, the sync, the credentials file |
| `20_engine.py` | sound in and out (PyAV), the models, the graphics card, the transcription engine |
| `30_ui.py` | the list's rows, the microphone, the player, the queue of transcriptions, the settings |
| `40_main.py` | the window |
| `50_run.py` | the self-test, the start |

**The recordings are the folder.** No index: what `recordings/` holds is what the list shows,
under the names the phone gives (`sync/Sync.kt`, `data/Store.kt` of the Android app):

    <base>.<ext>             the recording            <base>.json            title, date, length, language
    <base>.txt               the transcript           <base>.segments.json   its timed lines, who made it
    <base>_nettoye.m4a/.mp3  the listening copy       <base>.resume.txt      the main points
    <base>.error.txt         why a transcription failed (first line shown)

`<base>` is `yyyy-MM-dd_HH-mm_<title>` when the title was typed by hand, else
`yyyy-MM-dd_HH-mm_<four letters>`. The listening copy and the main points are made by the phone
(or by the workstation worker of the phone's private build); this app plays the first and shows
the second, and makes neither.

**The sync** mirrors the folder and the WebDAV folder by name. It remembers, per file, the
server's ETag and the local size and date at the last sync (`sync.json` in the app's data folder), which is how it tells « new here » from « deleted there ». Deleted elsewhere:
moved to `removed/<date>/`, emptied after thirty days. Changed on both sides: this computer's
version goes up. `<base>.busy` on the server says a computer is transcribing that recording —
the convention of the phone's workstation worker — so two computers never take the same one.

**The engine is this same program**, started with `--engine <job.json>`: a process of its own, so
the window stays light, « stop » is immediate (the process is ended) and the graphics card's
memory is given back. It says where it is in a progress file rather than on its standard output:
a windowed program has none on Windows.

**Recording** writes the microphone's raw sound to `session/<time>.pcm` as it comes, and encodes
it to AAC when « stop » is pressed. A `.pcm` found at start is a recording that was cut short:
it is encoded and filed then.

**Listening**: the file is decoded by PyAV and handed to the sound card (QAudioOutput), the same
way on the three systems — no system codec is needed, and every format the app can transcribe
it can also play.

## What was measured before choosing the transcription settings

On 12 December 2026, with Whisper large-v3 (CTranslate2, float16, an RTX 3090), on long
recordings glued from the public FLEURS test clips, forty sentences by different speakers per
language (7 to 10 minutes each), in three kinds:

- **even** — every voice at about the same level, short pauses;
- **uneven** — voices as if at different distances, levels spread over 24 dB;
- **noisy** — noise 15 dB under the voices and pauses of up to 9 seconds, where Whisper is known
  to invent sentences.

Word error rate against the reference text (numbers written in digits count as errors against
a reference that spells them, so no figure here can reach zero), and in brackets the number of
words that were **inserted** — said by nobody:

| settings | fr even | fr uneven | fr noisy | en even | en uneven | en noisy | de even | de uneven | de noisy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Whisper's default: each passage primed with the text before it | 20.4 % (61) | 16.2 % (75) | 28.4 % (177) | 10.5 % (29) | 10.8 % (25) | 35.5 % (244) | 31.8 % (153) | 5.5 % (11) | 11.6 % (52) |
| **each passage read for itself — what the app does** | 6.4 % (6) | 7.8 % (7) | 9.4 % (10) | 5.1 % (9) | 6.2 % (4) | 6.4 % (9) | 4.1 % (7) | 3.6 % (5) | 4.7 % (8) |
| … with word timings and the silence guard | 7.2 % (8) | 7.3 % (6) | 10.1 % (11) | 5.5 % (10) | 9.1 % (7) | 6.3 % (10) | 5.0 % (8) | 5.9 % (7) | 5.0 % (9) |
| … with every stretch of speech levelled first | 6.8 % (7) | 6.7 % (5) | 10.3 % (10) | 4.7 % (5) | 7.7 % (6) | 7.0 % (10) | 3.5 % (3) | 3.6 % (4) | 4.1 % (5) |
| batched reading (sixteen passages at once) | 9.6 % (5) | 10.2 % (5) | 11.6 % (8) | 5.0 % (6) | 6.5 % (6) | 6.3 % (8) | 4.1 % (4) | 5.5 % (3) | 4.9 % (4) |

What it shows:

- **Reading each passage for itself** (`condition_on_previous_text=False`) is the setting that
  matters: Whisper's default — each passage primed with the text before it — makes more errors on
  every one of the nine recordings, from one and a half times to eight times as many, nearly all
  of them inserted words: once a passage goes wrong, the following
  ones repeat it. This is the setting the app uses. (The test exaggerates it somewhat: its
  sentences are unrelated, so the text before never helps. In a real talk it helps a little
  with names — which is what « words to spell right » is for.)
- **The speech detector is needed**: on a first, harsher version of the noisy test, leaving
  it out took the French recording from 46 % of errors to 76 %, the English one from 70 % to
  81 % — silences and noise transcribed into sentences.
- **Batched reading** (several passages at once, as WhisperX does) is four times faster on a
  graphics card and as good in English and nearly so in German, but lost whole sentences in French. Not used: this
  app is for accuracy.
- **Bringing every stretch of speech to the same level first** made no steady difference, even
  with voices 24 dB apart: Whisper copes. Not done — the original recording is what is read.
- **Word timings with the « silence » guard** (`hallucination_silence_threshold`) made no steady
  difference either. Not used.

Speed, same day: on the graphics card about 27 times faster than the recording (an hour in
a little over two minutes); on the processor alone (20 threads, int8) about three times faster
than the recording, with 4.2 GB of memory in use.

« Words to spell right » was tried on a French sentence where the bare model wrote « fusil MCS »
for « fusil M16 »: with `M16` among the words, it wrote « M16 ».

## What is tested, and what is not

- `tests/test_core.py` — 41 checks: names, the folder, the paragraphs, the credentials file, and
  the sync with two computers and a phone's files around a real WebDAV server (wsgidav).
- `tests/test_ui.py` — 40 checks, in each of the six languages: the window driven as a person
  would (record, pause, stop, title, import, find, stop a transcription, a failure, settings,
  delete, the first transcription without the model, a recording cut short), with a stand-in for the microphone and the real engine process
  answering from a canned file; also that no text or field is drawn smaller than it asks for.
- `--self-test` in the built app, on each system: the libraries it carries, AAC written and read
  back, the engine process, the window.
- By hand on Linux (12 December 2026): the real microphone and sound card; French, English and
  German samples transcribed by the packaged engine on the graphics card and on the processor.
- Also by hand on Linux, the same day: the « quicker » model fetched from huggingface.co (stopped,
  then carried on from where it was) and used; NVIDIA's libraries fetched from pypi.org and a
  transcription run with them alone; the window against a WebDAV server (a recording brought
  in, one arriving from the phone, a rename, a deletion, the server gone).
- **Not tested**: a recording or a real transcription on Windows or macOS (the builds run there
  only on GitHub's machines); the graphics card on Windows; a real phone on the same WebDAV
  folder (the sync is tested against files laid out as the phone's code lays them out).

## Releasing

Bump `VERSION` in `parts/00_head.py`, `./build.sh`, commit, push, check `origin/main` is that
commit, tag `vX.Y.Z`: the workflow builds, tests and attaches the four files (`.deb`, Windows
installer, two `.dmg`).
