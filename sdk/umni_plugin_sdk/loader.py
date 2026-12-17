import importlib.util
import sys
import types
from pathlib import Path
from typing import Type

from .api import BasePlugin


def load_plugin_class(plugin_dir: str | Path, plugin_id: str, entry: str) -> Type[BasePlugin]:
    """Загрузить плагин как пакет, чтобы работали относительные импорты."""
    plugin_dir = Path(plugin_dir).resolve()
    if ":" not in entry:
        raise ValueError("entry должен быть в формате file.py:ClassName")
    module_part, class_name = entry.split(":", 1)
    module_part = module_part.strip()
    class_name = class_name.strip()

    if module_part.endswith(".py"):
        entry_path = plugin_dir / module_part
        module_suffix = Path(module_part).stem
    else:
        entry_path = plugin_dir / (module_part.replace(".", "/") + ".py")
        module_suffix = module_part.replace(".", "_")

    if not entry_path.is_file():
        raise FileNotFoundError(f"Entry file not found: {entry_path}")

    package_name = f"umni_plugin_{plugin_id}"
    package = types.ModuleType(package_name)
    package.__path__ = [str(plugin_dir)]
    package.__package__ = package_name
    package.__file__ = str(plugin_dir / "__init__.py")
    sys.modules[package_name] = package

    module_name = f"{package_name}.{module_suffix}"
    spec = importlib.util.spec_from_file_location(module_name, entry_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load plugin module: {entry_path}")
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    sys.modules[module_name] = module
    spec.loader.exec_module(module)

    plugin_class = getattr(module, class_name, None)
    if plugin_class is None:
        raise ImportError(f"Class {class_name} not found in {entry_path}")
    if not isinstance(plugin_class, type) or not issubclass(plugin_class, BasePlugin):
        raise TypeError(f"Class {class_name} is not a BasePlugin subclass")
    plugin_class.plugin_name = plugin_id
    plugin_class.plugin_dir = plugin_dir
    return plugin_class
