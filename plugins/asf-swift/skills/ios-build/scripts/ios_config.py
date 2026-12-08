#!/usr/bin/env python3
"""Resolves an iOS project's settings for the asf-swift ios-* skills.

Usage:
  python3 ios_config.py <project-dir> [--boot] [--json]
  eval "$(python3 ios_config.py <project-dir>)"

Sources, the first that names a key wins:
  1. the environment: SIMULATOR=<name|name (iOS X.Y)|UDID>, DERIVED_DATA=<dir>;
  2. <project-dir>/.claude/asf-swift.json, an object of the keys below;
  3. the "## iOS" section of <project-dir>/CLAUDE.md, one "- key: value" bullet per key (value may be in backticks);
  4. project.yml (XcodeGen): the project name, the application target, its PRODUCT_BUNDLE_IDENTIFIER (or
     bundleIdPrefix + target name), the unit-test and UI-test targets, the iOS deployment target;
  5. discovery: the only .xcworkspace or .xcodeproj under ios/ or the root, `xcodebuild -list`, `-showBuildSettings`,
     the newest available iPhone simulator whose runtime is at least the deployment target.
Paths are relative to <project-dir>. Prints IOS_* shell assignments (or JSON) and the keys that came from
project.yml or discovery in IOS_DISCOVERED. --boot also boots the simulator. Never reads .env.
"""
import json
import os
import re
import shlex
import subprocess
import sys

KEYS = {
    "workspace": "IOS_WORKSPACE", "project": "IOS_PROJECT", "scheme": "IOS_SCHEME", "bundle_id": "IOS_BUNDLE_ID",
    "simulator": "IOS_SIMULATOR", "configuration": "IOS_CONFIGURATION", "test_plan": "IOS_TEST_PLAN",
    "unit_tests": "IOS_UNIT_TESTS", "ui_tests": "IOS_UI_TESTS", "xcodegen": "IOS_XCODEGEN",
    "derived_data": "IOS_DERIVED_DATA", "build_script": "IOS_BUILD_SCRIPT", "test_script": "IOS_TEST_SCRIPT",
    "test_flags": "IOS_TEST_FLAGS", "launch_args": "IOS_LAUNCH_ARGS", "demo_args": "IOS_DEMO_ARGS",
    "screenshots_script": "IOS_SCREENSHOTS_SCRIPT", "store_screenshots": "IOS_STORE_SCREENSHOTS",
    "log_subsystem": "IOS_LOG_SUBSYSTEM", "min_ios": "IOS_MIN_IOS",
}
PATH_KEYS = {"workspace", "project", "xcodegen", "derived_data"}
SCRIPT_KEYS = ("build_script", "test_script", "screenshots_script", "store_screenshots")
DEFAULT_TEST_FLAGS = "-parallel-testing-enabled NO"
UDID_RE = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$", re.I)
SKIP_DIRS = ("build", "Pods", "node_modules", "DerivedData", ".git", ".build")


def read_json_config(root):
    path = os.path.join(root, ".claude", "asf-swift.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return {k: str(v) for k, v in data.items() if k in KEYS and v not in (None, "")} if isinstance(data, dict) else {}


def read_section(root):
    path = os.path.join(root, "CLAUDE.md")
    if not os.path.exists(path):
        return {}
    values, inside = {}, False
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if re.match(r"^##\s+iOS\s*$", line.strip()):
                inside = True
                continue
            if inside and re.match(r"^#{1,2}\s", line):
                break
            m = inside and re.match(r"^\s*[-*]\s+`?([a-z_]+)`?\s*:\s*(.+?)\s*$", line)
            if m and m.group(1) in KEYS:
                value = re.sub(r"\s+#.*$", "", m.group(2)).strip()
                if value.startswith("`") and value.count("`") >= 2:
                    value = value[1:value.index("`", 1)]
                if value not in ("", "-", "—"):
                    values[m.group(1)] = value
    return values


def parse_yaml_maps(text):
    """The nested mappings of a YAML file as dicts of scalars; sequences and anchors are skipped."""
    root = {}
    stack = [(-1, root)]
    for raw in text.splitlines():
        line = re.sub(r"\s+#.*$", "", raw.rstrip())
        if not line.strip() or line.lstrip().startswith(("#", "-")):
            continue
        indent = len(line) - len(line.lstrip())
        m = re.match(r"^\s*([^:\s][^:]*?)\s*:(?:\s+(.*))?$", line)
        if not m:
            continue
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        key, value = m.group(1).strip("'\""), (m.group(2) or "").strip()
        if value:
            parent[key] = value.strip("'\"")
        else:
            child = {}
            parent[key] = child
            stack.append((indent, child))
    return root


def from_project_yml(path):
    """Keys XcodeGen's spec states: project, scheme, bundle id, test targets, deployment target."""
    try:
        with open(path, encoding="utf-8") as handle:
            spec = parse_yaml_maps(handle.read())
    except OSError:
        return {}
    found = {}
    name = spec.get("name")
    if isinstance(name, str):
        found["project"] = os.path.join(os.path.dirname(path), name + ".xcodeproj")
    options = spec.get("options") if isinstance(spec.get("options"), dict) else {}
    prefix = options.get("bundleIdPrefix") if isinstance(options.get("bundleIdPrefix"), str) else None
    deployment = options.get("deploymentTarget") if isinstance(options.get("deploymentTarget"), dict) else {}
    if isinstance(deployment.get("iOS"), str):
        found["min_ios"] = deployment["iOS"]
    targets = spec.get("targets") if isinstance(spec.get("targets"), dict) else {}
    for target, body in targets.items():
        if not isinstance(body, dict):
            continue
        kind = body.get("type", "")
        if kind == "application" and "scheme" not in found and body.get("platform", "iOS") in ("iOS", "auto"):
            found["scheme"] = target
            settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
            base = settings.get("base") if isinstance(settings.get("base"), dict) else settings
            bundle = base.get("PRODUCT_BUNDLE_IDENTIFIER") if isinstance(base, dict) else None
            if isinstance(bundle, str) and "$" not in bundle:
                found["bundle_id"] = bundle
            elif prefix:
                found["bundle_id"] = "%s.%s" % (prefix, target)
        elif kind == "bundle.unit-test" and "unit_tests" not in found:
            found["unit_tests"] = target
        elif kind == "bundle.ui-testing" and "ui_tests" not in found:
            found["ui_tests"] = target
    return found


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def find_containers(root):
    found = {"workspace": [], "project": []}
    for base in (os.path.join(root, "ios"), root):
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, _ in os.walk(base):
            depth = dirpath[len(base):].count(os.sep)
            for d in list(dirnames):
                full = os.path.join(dirpath, d)
                if d.endswith(".xcworkspace"):
                    found["workspace"].append(full)
                    dirnames.remove(d)
                elif d.endswith(".xcodeproj"):
                    found["project"].append(full)
                    dirnames.remove(d)
                elif d in SKIP_DIRS or d.startswith("."):
                    dirnames.remove(d)
            if depth >= 1:
                dirnames[:] = []
        if found["workspace"] or found["project"]:
            break
    return found


def find_project_yml(root):
    for base in (root, os.path.join(root, "ios")):
        candidate = os.path.join(base, "project.yml")
        if os.path.isfile(candidate):
            return candidate
    return None


def _version(text):
    parts = re.findall(r"\d+", text or "")
    return tuple(int(p) for p in (parts + ["0"])[:2]) if parts else (0, 0)


def simulator_udid(name, min_ios="17.0", devices=None):
    """The UDID of an available simulator: the named one (optionally `name (iOS X.Y)`), or with no name the newest
    iPhone on the newest runtime at least `min_ios`."""
    if name and UDID_RE.match(name):
        return name, name
    runtime = None
    m = re.match(r"^(.*?)\s*\(iOS\s*(\d+)(?:\.(\d+))?\)\s*$", name or "")
    if m:
        name, runtime = m.group(1), (int(m.group(2)), int(m.group(3) or 0))
    if devices is None:
        devices = json.loads(run(["xcrun", "simctl", "list", "devices", "available", "-j"]) or "{}").get("devices", {})

    def version(rt):
        v = re.search(r"iOS-(\d+)-(\d+)", rt)
        return (int(v.group(1)), int(v.group(2))) if v else (0, 0)

    floor = _version(min_ios)
    for rt in sorted(devices, key=version, reverse=True):
        if "iOS" not in rt or version(rt) < floor or (runtime and version(rt) != runtime):
            continue
        candidates = [d for d in devices[rt] if d.get("isAvailable", True)]
        if name:
            candidates = [d for d in candidates if d["name"] == name]
        else:
            candidates = sorted((d for d in candidates if d["name"].startswith("iPhone")),
                                key=lambda d: d["name"], reverse=True)
        if candidates:
            return candidates[0]["udid"], candidates[0]["name"]
    return "", name or ""


def resolve(root, env=None):
    """The settings dict (keys of KEYS plus root and dir) and the list of keys that were not configured."""
    env = os.environ if env is None else env
    cfg = read_section(root)
    cfg.update(read_json_config(root))
    for key in PATH_KEYS & cfg.keys():
        cfg[key] = os.path.normpath(os.path.join(root, cfg[key]))
    discovered = []

    spec = cfg.get("xcodegen") or find_project_yml(root)
    if spec and os.path.isfile(spec):
        if "xcodegen" not in cfg:
            cfg["xcodegen"] = spec
            discovered.append("xcodegen")
        for key, value in from_project_yml(spec).items():
            if key == "project" and ("workspace" in cfg or "project" in cfg):
                continue
            if key not in cfg:
                cfg[key] = value
                discovered.append(key)

    if "workspace" not in cfg and "project" not in cfg:
        found = find_containers(root)
        kind = "workspace" if found["workspace"] else "project"
        if len(found[kind]) != 1:
            raise SystemExit("ios_config: cannot pick an Xcode %s in %s: %s; set \"%s\" in .claude/asf-swift.json"
                             % (kind, root, found[kind] or "none found", kind))
        cfg[kind] = found[kind][0]
        discovered.append(kind)
    container = ["-workspace", cfg["workspace"]] if "workspace" in cfg else ["-project", cfg["project"]]
    ios_dir = os.path.dirname(cfg.get("workspace") or cfg["project"])
    if "derived_data" not in cfg:
        cfg["derived_data"] = os.path.join(ios_dir, "build", "DerivedData")
        discovered.append("derived_data")

    if any(k not in cfg for k in ("scheme", "unit_tests", "ui_tests")) and os.path.exists(container[1]):
        listing = json.loads(run(["xcodebuild", "-list", "-json", *container]) or "{}")
        info = listing.get("workspace") or listing.get("project") or {}
        if "scheme" not in cfg:
            schemes = info.get("schemes", [])
            base = os.path.splitext(os.path.basename(container[1]))[0]
            apps = [s for s in schemes if not re.search(r"Tests|Widget|Clip|Watch|Share|Extension", s)]
            pick = base if base in schemes else (apps[0] if apps else (schemes[0] if schemes else ""))
            if not pick:
                raise SystemExit("ios_config: no schemes found; set \"scheme\" in .claude/asf-swift.json")
            cfg["scheme"] = pick
            discovered.append("scheme")
        targets = info.get("targets", [])
        for key, pattern in (("ui_tests", r"UITests$"), ("unit_tests", r"(?<!UI)Tests$")):
            if key not in cfg:
                match = [t for t in targets if re.search(pattern, t)]
                if match:
                    cfg[key] = match[0]
                    discovered.append(key)

    if "bundle_id" not in cfg and os.path.exists(container[1]):
        out = run(["xcodebuild", "-showBuildSettings", "-json", *container, "-scheme", cfg["scheme"],
                   "-destination", "generic/platform=iOS Simulator"])
        try:
            entries = json.loads(out)
        except ValueError:
            entries = []
        for entry in entries:
            settings = entry.get("buildSettings", {})
            if settings.get("WRAPPER_EXTENSION") == "app" and settings.get("PRODUCT_BUNDLE_IDENTIFIER"):
                cfg["bundle_id"] = settings["PRODUCT_BUNDLE_IDENTIFIER"]
                discovered.append("bundle_id")
                break

    cfg.setdefault("configuration", "Debug")
    cfg.setdefault("test_flags", DEFAULT_TEST_FLAGS)
    cfg.setdefault("min_ios", "17.0")
    if env.get("SIMULATOR"):
        cfg["simulator"] = env["SIMULATOR"]
    if env.get("DERIVED_DATA"):
        cfg["derived_data"] = env["DERIVED_DATA"]
    if "log_subsystem" not in cfg and cfg.get("bundle_id"):
        cfg["log_subsystem"] = cfg["bundle_id"]
    for key in SCRIPT_KEYS:
        if key in cfg and not os.path.isabs(cfg[key].split()[0]):
            cfg[key] = os.path.join(root, cfg[key])
    cfg["root"], cfg["dir"] = root, ios_dir
    return cfg, discovered


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    root = os.path.abspath(args[0])
    cfg, discovered = resolve(root)
    udid, simulator = simulator_udid(cfg.get("simulator", ""), cfg["min_ios"])
    if "simulator" not in cfg:
        discovered.append("simulator")
    cfg["simulator"] = simulator
    if udid and "--boot" in sys.argv:
        subprocess.run(["xcrun", "simctl", "boot", udid], capture_output=True)
        subprocess.run(["xcrun", "simctl", "bootstatus", udid, "-b"], capture_output=True)

    out = {KEYS[k]: v for k, v in cfg.items() if k in KEYS}
    out.update({"IOS_ROOT": cfg["root"], "IOS_DIR": cfg["dir"], "IOS_UDID": udid,
                "IOS_DISCOVERED": " ".join(discovered)})
    if "--json" in sys.argv:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        for key, value in out.items():
            print("%s=%s" % (key, shlex.quote(value)))
    if not udid:
        print("ios_config: no available simulator '%s' on iOS >= %s (create one: xcrun simctl create '<name>' "
              "<device-type> <runtime>)" % (cfg["simulator"] or "iPhone", cfg["min_ios"]), file=sys.stderr)


if __name__ == "__main__":
    main()
