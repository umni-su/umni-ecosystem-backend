import gettext
from pathlib import Path
from typing import Optional

_plugin_dir: Optional[Path] = None
_language: str = "en"
_translations: dict[str, gettext.NullTranslations] = {}


def set_context(plugin_dir: str | Path | None, language: str | None = None) -> None:
    global _plugin_dir, _language
    _plugin_dir = Path(plugin_dir) if plugin_dir else None
    if language:
        _language = language
    _translations.clear()


def _get_translation(lang: str | None = None) -> gettext.NullTranslations:
    language = lang or _language
    if language in _translations:
        return _translations[language]
    if _plugin_dir is None:
        translation = gettext.NullTranslations()
    else:
        translation = gettext.translation(
            "messages",
            localedir=str(_plugin_dir / "l10n"),
            languages=[language],
            fallback=True,
        )
    _translations[language] = translation
    return translation


def translate(message: str, lang: str | None = None, **kwargs) -> str:
    translated = _get_translation(lang).gettext(str(message))
    if kwargs:
        try:
            return translated.format(**kwargs)
        except (KeyError, ValueError):
            return translated
    return translated


def _(message: str, lang: str | None = None, **kwargs) -> str:
    return translate(message, lang=lang, **kwargs)
