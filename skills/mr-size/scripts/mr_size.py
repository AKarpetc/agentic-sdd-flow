"""Prints the MR size line: the branch diff without tests, split into logic, models and contracts, EF migrations and other files.

usage: mr_size.py <repo> <merge-base> [-v]   # -v lists every file with its kind
"""
import re, subprocess, sys
repo, base = sys.argv[1], sys.argv[2]
verbose = "-v" in sys.argv
METHOD = re.compile(r'^\s*(?!\[)(?:(?:public|internal|private|protected|static|async|override|virtual|sealed|partial|abstract)\s+)+[\w<>\[\],.?\s]+\s+\w+\s*(<[^>]*>)?\s*\(')
def kind(path):
    if re.search(r'(^|/)[^/]*Tests?[^/]*/|Tests?\.cs$', path): return "tests"
    if re.search(r'(^|/)Migrations/', path): return "migrations"
    if not path.endswith(".cs"): return "other"
    try:
        text = subprocess.run(["git", "-C", repo, "show", f"HEAD:{path}"], capture_output=True, text=True).stdout
    except Exception:
        return "logic"
    if not text: return "logic"
    return "logic" if any(METHOD.match(l) for l in text.splitlines()) else "models"
rows = subprocess.run(["git", "-C", repo, "diff", "--numstat", f"{base}...HEAD"], capture_output=True, text=True).stdout.splitlines()
tot = {}
for r in rows:
    a, d, path = r.split("\t", 2)
    k = kind(path)
    f, A, D = tot.get(k, (0, 0, 0))
    tot[k] = (f + 1, A + int(a), D + int(d))
    if verbose: print(f"{k:10} +{a}/-{d}  {path}")
def files(n):
    return f"{n} file" if n == 1 else f"{n} files"
def fmt(k, label):
    f, a, d = tot[k]
    return f"{label} {files(f)} +{a}/−{d}"
parts = [fmt(k, l) for k, l in (("logic", "logic"), ("models", "models and contracts"), ("migrations", "EF migrations"), ("other", "other")) if k in tot]
s = tuple(map(sum, zip(*(tot[k] for k in ("logic", "models", "migrations", "other") if k in tot))))
t = tot.get("tests", (0, 0, 0))
print(f"Without tests: {files(s[0])}, +{s[1]}/−{s[2]} ({', '.join(parts)}). Tests: {files(t[0])}, +{t[1]}/−{t[2]}.")
