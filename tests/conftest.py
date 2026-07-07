"""Load the plugin exactly the way Hermes' PluginManager does.

Hermes imports a directory plugin's ``__init__.py`` as
``hermes_plugins.<slug>`` with ``submodule_search_locations`` pointing at the
plugin directory (see ``hermes_cli/plugins.py::_load_directory_module``).
Mirroring that here means the test run doubles as a loader-compatibility
check: if relative imports or module layout break under that scheme, the
suite fails the same way a real install would.

The loaded package is also aliased as plain ``know_fast`` so the test module
(shared with the PyPI package) imports unchanged.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
_NS_PARENT = "hermes_plugins"
_MODULE_NAME = f"{_NS_PARENT}.know_fast"


def _load_plugin_package() -> types.ModuleType:
    if _NS_PARENT not in sys.modules:
        ns_pkg = types.ModuleType(_NS_PARENT)
        ns_pkg.__path__ = []  # type: ignore[attr-defined]
        ns_pkg.__package__ = _NS_PARENT
        sys.modules[_NS_PARENT] = ns_pkg

    spec = importlib.util.spec_from_file_location(
        _MODULE_NAME,
        PLUGIN_DIR / "__init__.py",
        submodule_search_locations=[str(PLUGIN_DIR)],
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = _MODULE_NAME
    module.__path__ = [str(PLUGIN_DIR)]  # type: ignore[attr-defined]
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


_pkg = _load_plugin_package()
sys.modules.setdefault("know_fast", _pkg)
for _sub in ("client", "tools", "provider"):
    sys.modules.setdefault(
        f"know_fast.{_sub}",
        importlib.import_module(f"{_MODULE_NAME}.{_sub}"),
    )
