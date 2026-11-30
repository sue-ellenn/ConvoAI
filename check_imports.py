import ast, importlib, sys

tree = ast.parse(open("furhat.py", encoding="utf-8").read())
names = set()
for n in ast.walk(tree):
    if isinstance(n, ast.Import):
        names |= {a.name.split(".")[0] for a in n.names}
    elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
        names.add(n.module.split(".")[0])

missing = []
for name in sorted(x for x in names if x not in sys.stdlib_module_names):
    try:
        importlib.import_module(name)
    except Exception as e:
        missing.append((name, repr(e)))

if missing:
    print("MISSING:", missing)
    sys.exit(1)
print("all imports ok")