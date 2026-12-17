import hashlib
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from config.settings import settings
from services.plugins.installer import MAX_ARCHIVE_SIZE, PluginInstallError
from services.plugins.manifest import PLUGIN_API_VERSION


class CatalogError(Exception):
    pass


class CatalogVersion(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: str
    api_version: int = PLUGIN_API_VERSION
    min_ecosystem_version: Optional[str] = None
    download_url: str
    sha256: Optional[str] = None
    size: Optional[int] = None
    published_at: Optional[str] = None
    changelog: Optional[str] = None


class CatalogPlugin(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    display_name: str
    summary: Optional[str] = None
    description: Optional[str] = None
    author: Optional[str] = None
    homepage: Optional[str] = None
    repository: Optional[str] = None
    icon_url: Optional[str] = None
    screenshots: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    versions: List[CatalogVersion] = Field(default_factory=list)


class CatalogIndex(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    schema_version: int = Field(1, alias="schema")
    generated_at: Optional[str] = None
    plugins: List[CatalogPlugin] = Field(default_factory=list)


class CatalogService:
    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = self.cache_dir / "index.json"

    @property
    def catalog_url(self) -> str:
        return (settings.PLUGIN_CATALOG_URL or "").strip()

    def get_index(self, force: bool = False) -> Dict[str, Any]:
        cached = self._read_cache()
        if cached and not force:
            age = time.time() - self.cache_file.stat().st_mtime
            if age < settings.PLUGIN_CATALOG_TTL:
                return cached
        try:
            return self._fetch()
        except Exception as e:
            if cached:
                Logger.warn(f"Plugin catalog refresh failed, using cache: {e}", LoggerType.PLUGINS)
                return cached
            raise CatalogError(str(e))

    def _read_cache(self) -> Optional[Dict[str, Any]]:
        if not self.cache_file.is_file():
            return None
        try:
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            index = CatalogIndex.model_validate(data)
            return index.model_dump(by_alias=True)
        except Exception:
            return None

    def _fetch(self) -> Dict[str, Any]:
        url = self.catalog_url
        if not url:
            raise CatalogError("PLUGIN_CATALOG_URL не настроен")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise CatalogError("PLUGIN_CATALOG_URL должен быть http/https")
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "umni-ecosystem-backend", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(5 * 1024 * 1024)
        try:
            data = json.loads(raw.decode("utf-8"))
            index = CatalogIndex.model_validate(data)
        except Exception as e:
            raise CatalogError(f"Некорректный индекс магазина: {e}")
        tmp = self.cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(index.model_dump(by_alias=True), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.cache_file)
        return index.model_dump(by_alias=True)

    def find_plugin(self, plugin_id: str, version: Optional[str] = None) -> Tuple[CatalogPlugin, CatalogVersion]:
        index = CatalogIndex.model_validate(self.get_index())
        plugin = next((p for p in index.plugins if p.id == plugin_id), None)
        if plugin is None:
            raise CatalogError(f"Плагин '{plugin_id}' не найден в магазине")
        versions = [
            v for v in plugin.versions
            if v.api_version == PLUGIN_API_VERSION
        ]
        if version:
            versions = [v for v in versions if v.version == version]
            if not versions:
                raise CatalogError(f"Версия {version} плагина '{plugin_id}' недоступна или несовместима")
            return plugin, versions[0]
        if not versions:
            raise CatalogError(f"Нет совместимых версий плагина '{plugin_id}'")

        def version_key(item: CatalogVersion):
            try:
                from packaging.version import Version
                return Version(item.version)
            except Exception:
                return item.version

        versions.sort(key=version_key)
        return plugin, versions[-1]

    def download(self, version: CatalogVersion, dest: Path) -> Path:
        url = urllib.parse.urljoin(self.catalog_url + "/" if self.catalog_url else "", version.download_url)
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise PluginInstallError("URL загрузки плагина должен быть http/https")
        if version.size and version.size > MAX_ARCHIVE_SIZE:
            raise PluginInstallError("Архив плагина слишком большой")
        request = urllib.request.Request(url, headers={"User-Agent": "umni-ecosystem-backend"})
        digest = hashlib.sha256()
        size = 0
        try:
            with urllib.request.urlopen(request, timeout=30) as response, open(dest, "wb") as output:
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_ARCHIVE_SIZE:
                        raise PluginInstallError("Архив плагина слишком большой")
                    digest.update(chunk)
                    output.write(chunk)
        except PluginInstallError:
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
            raise
        except Exception as e:
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
            raise PluginInstallError(f"Не удалось скачать плагин: {e}")
        actual = digest.hexdigest()
        if version.sha256 and actual.lower() != version.sha256.lower():
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
            raise PluginInstallError("Контрольная сумма архива не совпадает")
        return dest
