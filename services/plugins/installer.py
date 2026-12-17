import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import venv
import zipfile
from pathlib import Path, PurePosixPath
from typing import Dict, Optional, Tuple

from services.plugins.manifest import (
    MANIFEST_FILE,
    SDK_DIR,
    ManifestError,
    PluginManifest,
    check_api_version,
    load_manifest,
)

MAX_ARCHIVE_SIZE = 50 * 1024 * 1024
MAX_EXTRACTED_SIZE = 100 * 1024 * 1024
MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_FILES = 2000
IGNORED_PARTS = {"__MACOSX", "__pycache__", ".venv", ".git", ".idea"}


class PluginInstallError(Exception):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_zip_safe(zip_path: Path, dest_dir: Path) -> None:
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise PluginInstallError("Архив не найден")
    if zip_path.stat().st_size > MAX_ARCHIVE_SIZE:
        raise PluginInstallError("Архив слишком большой")
    if not zipfile.is_zipfile(zip_path):
        raise PluginInstallError("Файл не является ZIP-архивом")

    dest_dir = Path(dest_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    total_uncompressed = 0
    file_count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES * 2:
            raise PluginInstallError("В архиве слишком много файлов")
        for info in infos:
            if info.flag_bits & 0x1:
                raise PluginInstallError("Зашифрованные архивы не поддерживаются")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise PluginInstallError("Символические ссылки в архиве запрещены")
            raw_name = info.filename.replace("\\", "/")
            if "\x00" in raw_name:
                raise PluginInstallError("Недопустимое имя файла в архиве")
            if raw_name.startswith("/"):
                raise PluginInstallError("Абсолютные пути в архиве запрещены")
            parts = [part for part in PurePosixPath(raw_name).parts if part not in ("", ".")]
            if any(part == ".." for part in parts):
                raise PluginInstallError("Выход за пределы папки плагина запрещён")
            if any(part in IGNORED_PARTS for part in parts):
                continue
            if not parts or (parts and parts[-1] == ".DS_Store"):
                continue
            if info.is_dir():
                target_dir = (dest_dir.joinpath(*parts)).resolve()
                if not target_dir.is_relative_to(dest_dir):
                    raise PluginInstallError("Некорректный путь в архиве")
                target_dir.mkdir(parents=True, exist_ok=True)
                continue
            file_count += 1
            if file_count > MAX_FILES:
                raise PluginInstallError("В архиве слишком много файлов")
            if info.file_size > MAX_FILE_SIZE:
                raise PluginInstallError(f"Файл {raw_name} слишком большой")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_EXTRACTED_SIZE:
                raise PluginInstallError("Распакованный архив слишком большой")
            target = dest_dir.joinpath(*parts).resolve()
            if not target.is_relative_to(dest_dir):
                raise PluginInstallError("Некорректный путь в архиве")
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with zf.open(info, "r") as source, open(target, "wb") as output:
                while True:
                    chunk = source.read(64 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_FILE_SIZE:
                        raise PluginInstallError(f"Файл {raw_name} слишком большой")
                    output.write(chunk)


def find_plugin_root(extracted_dir: Path) -> Path:
    extracted_dir = Path(extracted_dir)
    if (extracted_dir / MANIFEST_FILE).is_file():
        return extracted_dir
    candidates = []
    for child in extracted_dir.iterdir():
        if child.is_dir() and child.name not in IGNORED_PARTS and (child / MANIFEST_FILE).is_file():
            candidates.append(child)
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise PluginInstallError(f"В архиве не найден {MANIFEST_FILE}")
    raise PluginInstallError("В архиве найдено несколько плагинов — нужен один")


def validate_plugin_tree(plugin_root: Path, manifest: PluginManifest) -> None:
    plugin_root = Path(plugin_root).resolve()
    try:
        check_api_version(manifest)
    except ManifestError as e:
        raise PluginInstallError(str(e))
    module_part = manifest.entrypoint.split(":", 1)[0].strip()
    if module_part.endswith(".py"):
        entry_path = plugin_root / module_part
    else:
        entry_path = plugin_root / (module_part.replace(".", "/") + ".py")
    try:
        entry_path.resolve().relative_to(plugin_root)
    except ValueError:
        raise PluginInstallError("entrypoint выходит за пределы папки плагина")
    if not entry_path.is_file():
        raise PluginInstallError(f"Не найден entrypoint: {module_part}")
    if manifest.requirements:
        req_path = (plugin_root / manifest.requirements).resolve()
        try:
            req_path.relative_to(plugin_root)
        except ValueError:
            raise PluginInstallError("Путь requirements выходит за пределы папки плагина")

    for py_file in plugin_root.rglob("*.py"):
        if any(part in IGNORED_PARTS for part in py_file.parts):
            continue
        try:
            ast.parse(py_file.read_text(encoding="utf-8"))
        except SyntaxError as e:
            raise PluginInstallError(f"Синтаксическая ошибка в {py_file.relative_to(plugin_root)}: {e}")


def prepare_staging(zip_path: Path, work_dir: Path) -> Tuple[Path, PluginManifest]:
    work_dir = Path(work_dir)
    extracted = work_dir / "extracted"
    extract_zip_safe(zip_path, extracted)
    plugin_root = find_plugin_root(extracted)
    try:
        manifest = load_manifest(plugin_root)
    except ManifestError as e:
        raise PluginInstallError(str(e))
    validate_plugin_tree(plugin_root, manifest)
    return plugin_root, manifest


def requirements_file(plugin_root: Path, manifest: PluginManifest) -> Optional[Path]:
    if not manifest.requirements:
        return None
    path = Path(plugin_root) / manifest.requirements
    return path if path.is_file() else None


def requirements_hash(plugin_root: Path, manifest: PluginManifest) -> Optional[str]:
    req = requirements_file(plugin_root, manifest)
    if req is None:
        return None
    return sha256_file(req)


def venv_python(env_dir: Path) -> Path:
    env_dir = Path(env_dir)
    if sys.platform == "win32":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


def create_plugin_env(env_dir: Path) -> Path:
    env_dir = Path(env_dir)
    if env_dir.exists():
        shutil.rmtree(env_dir, ignore_errors=True)
    try:
        # Видимые системные пакеты backend дают pydantic для SDK без лишних скачиваний.
        venv.create(env_dir, with_pip=True, system_site_packages=True)
    except Exception as e:
        raise PluginInstallError(f"Не удалось создать окружение плагина: {e}")
    python_exe = venv_python(env_dir)
    if not python_exe.is_file():
        raise PluginInstallError("В окружении плагина не найден python")
    return python_exe


def install_requirements(
    python_exe: Path,
    plugin_root: Path,
    manifest: PluginManifest,
    timeout: int = 300,
) -> None:
    req = requirements_file(plugin_root, manifest)
    if req is None:
        return
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [
                str(python_exe),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                "-r",
                str(req),
            ],
            cwd=str(plugin_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise PluginInstallError("Таймаут установки зависимостей плагина")
    except Exception as e:
        raise PluginInstallError(f"Ошибка установки зависимостей: {e}")
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "")[-1500:]
        raise PluginInstallError(f"Не удалось установить зависимости плагина: {tail}")


def run_preflight(
    python_exe: Path,
    plugin_root: Path,
    manifest: PluginManifest,
    language: str = "en",
    timeout: int = 60,
) -> Dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SDK_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [
                str(python_exe),
                "-m",
                "umni_plugin_sdk.preflight",
                "--plugin-dir",
                str(plugin_root),
                "--plugin-id",
                manifest.id,
                "--entry",
                manifest.entrypoint,
                "--language",
                language,
            ],
            cwd=str(plugin_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise PluginInstallError("Плагин не прошёл проверку импорта вовремя")
    except Exception as e:
        raise PluginInstallError(f"Ошибка проверки плагина: {e}")
    parsed = None
    for line in reversed((result.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if result.returncode != 0 or not parsed or not parsed.get("ok"):
        error = (parsed or {}).get("error") or (result.stderr or result.stdout or "")[-1500:]
        raise PluginInstallError(f"Плагин не прошёл проверку: {error}")
    return parsed
