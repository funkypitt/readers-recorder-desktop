#!/bin/bash
# The app and everything it needs in one folder (PyInstaller): dist/<name>/ on Linux and Windows,
# dist/<name>.app on macOS. Run from anywhere, in a Python that has the app's requirements and
# pyinstaller. usage: packaging/build-app.sh "Readers Recorder" [icon]
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; cd "$HERE/.."
NAME="${1:-readers-recorder}"; ICON="$2"
./build.sh
SEP=":"; case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) SEP=";";; esac
ARGS=(--noconfirm --windowed --name "$NAME"
      --add-data "packaging/readers-recorder.png${SEP}."
      --add-data "packaging/fonts${SEP}fonts"
      --collect-data faster_whisper
      --collect-all ctranslate2
      --collect-binaries onnxruntime --collect-data onnxruntime --collect-submodules onnxruntime.capi
      --collect-all av
      --collect-submodules tokenizers
      --exclude-module pyarrow --exclude-module jiwer --exclude-module torch --exclude-module matplotlib
      --exclude-module onnxruntime.quantization --exclude-module onnxruntime.transformers --exclude-module onnxruntime.tools
      --exclude-module tkinter --exclude-module IPython --exclude-module pytest)
[ -n "$ICON" ] && ARGS+=(--icon "$ICON")
[ "$(uname -s)" = Darwin ] && ARGS+=(--osx-bundle-identifier ch.gallaz.readersrecorder)
python -m PyInstaller "${ARGS[@]}" readers_recorder.py
