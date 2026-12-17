import json
import re
import sys
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

SDK_DIR = Path(__file__).resolve().parents[2] / "sdk"
if str(SDK_DIR) not in sys.path:
    sys.path.append(str(SDK_DIR))

from umni_plugin_sdk.version import PLUGIN_API_VERSION  # noqa: E402

PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
RESERVED_IDS = {"core", "custom", "template", "default"}
MANIFEST_FILE = "plugin.json"


class PluginManifest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    schema_version: int = Field(1, alias="schema")
    id: str
    display_name: str
    version: str
    description: str = ""
    author: str = ""
    url: Optional[str] = None
    homepage: Optional[str] = None
    repository: Optional[str] = None
    license: Optional[str] = None
    entrypoint: str
    api_version: int = PLUGIN_API_VERSION
    min_ecosystem_version: Optional[str] = None
    requirements: str = "requirements.txt"
    tags: List[str] = Field(default_factory=list)
    icon: str = "logo.png"
    screenshots: List[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        value = (value or "").strip()
        if not PLUGIN_ID_RE.match(value):
            raise ValueError("id должен быть в формате ^[a-z][a-z0-9_]*$")
        if value in RESERVED_IDS:
            raise ValueError(f"id '{value}' зарезервирован")
        if not value.isidentifier() or value in sys.stdlib_module_names:
            raise ValueError(f"id '{value}' нельзя использовать как имя модуля")
        return value

    @field_validator("entrypoint")
    @classmethod
    def validate_entrypoint(cls, value: str) -> str:
        value = (value or "").strip()
        if ":" not in value:
            raise ValueError("entrypoint должен быть в формате file.py:ClassName")
        module, class_name = value.split(":", 1)
        if not module or not class_name:
            raise ValueError("entrypoint должен быть в формате file.py:ClassName")
        return value


class ManifestError(Exception):
    pass


def load_manifest(plugin_dir: Path) -> PluginManifest:
    manifest_path = Path(plugin_dir) / MANIFEST_FILE
    if not manifest_path.is_file():
        raise ManifestError(f"Не найден {MANIFEST_FILE} в {plugin_dir}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ManifestError(f"Ошибка чтения {MANIFEST_FILE}: {e}")
    try:
        return PluginManifest.model_validate(data)
    except Exception as e:
        raise ManifestError(f"Некорректный {MANIFEST_FILE}: {e}")


def check_api_version(manifest: PluginManifest) -> None:
    if manifest.api_version != PLUGIN_API_VERSION:
        raise ManifestError(
            f"Плагин требует api_version={manifest.api_version}, "
            f"backend поддерживает {PLUGIN_API_VERSION}"
        )
