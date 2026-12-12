#!/bin/bash
# The app is one file, readers_recorder.py; it is kept in parts/ to stay readable. This glues them.
set -e
cd "$(dirname "$0")"
cat parts/00_head.py parts/05_languages.py parts/10_core.py parts/20_engine.py parts/30_ui.py parts/40_main.py parts/50_run.py > readers_recorder.py
chmod +x readers_recorder.py
"$(command -v python3 || command -v python)" -c "import ast; ast.parse(open('readers_recorder.py', encoding='utf-8').read())"
