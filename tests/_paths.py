"""Shared locations and loaders for the plugin's test-suite (stdlib unittest only)."""

import importlib.util
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_SCRIPTS = os.path.join(REPO_ROOT, "scripts")
CORE_ROOT = os.path.join(REPO_ROOT, "plugins", "agentic-sdd-flow")
DOTNET_ROOT = os.path.join(REPO_ROOT, "plugins", "asf-dotnet")
TS_ROOT = os.path.join(REPO_ROOT, "plugins", "asf-typescript")
TS_SCRIPTS = os.path.join(TS_ROOT, "scripts")
PY_ROOT = os.path.join(REPO_ROOT, "plugins", "asf-python")
PY_SCRIPTS = os.path.join(PY_ROOT, "scripts")
PLUGIN_ROOTS = (CORE_ROOT, DOTNET_ROOT)
CORE_SCRIPTS = os.path.join(CORE_ROOT, "scripts")
CORE_BIN = os.path.join(CORE_ROOT, "bin")
CORE_RULES = os.path.join(CORE_ROOT, "rules")
DOTNET_SCRIPTS = os.path.join(DOTNET_ROOT, "scripts")
DOTNET_BIN = os.path.join(DOTNET_ROOT, "bin")
DOTNET_RULES = os.path.join(DOTNET_ROOT, "rules")

if CORE_SCRIPTS not in sys.path:
    sys.path.insert(0, CORE_SCRIPTS)

# The suite must not depend on the load of the machine it runs on; the resource tests turn the gate on.
os.environ.setdefault("ASF_HUB_RESOURCES", "off")


def load_module(name, path):
    """Imports a script whose filename is not a valid module name (e.g. check-rules.py)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hook_env(**extra):
    """A subprocess environment with no inherited project/plugin-data pointers."""
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_DATA")}
    env.update(extra)
    return env

SWIFT_ROOT = os.path.join(REPO_ROOT, "plugins", "asf-swift")
SWIFT_SCRIPTS = os.path.join(SWIFT_ROOT, "scripts")
CONSOLE_ROOT = os.path.join(REPO_ROOT, "plugins", "asf-console")
CONSOLE_SCRIPTS = os.path.join(CONSOLE_ROOT, "scripts")

if CONSOLE_SCRIPTS not in sys.path:
    sys.path.append(CONSOLE_SCRIPTS)
