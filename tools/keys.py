#!/usr/bin/env python3
"""Every text the app shows — the keys of _() — and whether each has its five translations.
usage: tools/keys.py          lists the keys that are missing from parts/05_languages.py
       tools/keys.py --all    lists every key"""
import ast, os, sys
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
keys = []
for name in sorted(os.listdir(os.path.join(here, "parts"))):
    tree = ast.parse(open(os.path.join(here, "parts", name), encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_" and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value not in keys:
                keys.append(a.value)
ns = {"os": os, "system_locale": lambda: "en_US"}
exec(open(os.path.join(here, "parts", "05_languages.py"), encoding="utf-8").read(), ns)
table = ns["_T"]
labels = ["white on black", "black on white", "lavender", "sage", "nordic", "terracotta", "coquette", "activist", "sultry", "nature"]
keys += [k for k in labels if k not in keys]
missing = [k for k in keys if k not in table]
unused = [k for k in table if k not in keys]
bad = [k for k, v in table.items() if len(v) != 5 or any(("%1" in k) != ("%1" in x) or ("%2" in k) != ("%2" in x) for x in v)]
for k in (keys if "--all" in sys.argv else missing):
    print(repr(k))
print(f"{len(keys)} keys, {len(missing)} missing, {len(unused)} unused {unused[:5]}, {len(bad)} malformed {bad[:5]}", file=sys.stderr)
sys.exit(1 if missing or bad else 0)
