#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  #
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Универсальная подготовка текста для TTS по JSON-профилям языков.

Алгоритм не содержит языковых словарей. Вся специфика языка лежит в
`tts/locales/<lang>.json`: замены фраз, термины, символы/единицы и правила
обработки латиницы (`keep`, `spell` или `transliterate`).
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

LOCALES_DIR = Path(__file__).resolve().parent / 'tts' / 'locales'
LATIN_TOKEN_RE = re.compile(r'[A-Za-z][A-Za-z0-9._-]*')
SEPARATOR_RE = re.compile(r'([._-]+)')
PIECE_RE = re.compile(r'[A-Za-z]+|\d+')
PUNCT_BEFORE_LETTER_RE = re.compile(r'([,.;:!?])(?=[^\W\d_«„"\'(])', re.UNICODE)


def _empty_profile() -> dict[str, Any]:
    return {
        'phrase_pattern': None,
        'phrase_lookup': {},
        'terms': {},
        'symbols': (),
        'latin': {
            'mode': 'keep',
            'spell_max_length': 0,
            'letter_names': {},
            'rules': (),
        },
    }


def _normalize_profile(data: dict[str, Any]) -> dict[str, Any]:
    phrases = data.get('phrase_replacements') or {}
    phrase_lookup = {
        str(key).lower(): str(value)
        for key, value in phrases.items()
        if str(key).strip()
    }
    phrase_pattern = None
    if phrase_lookup:
        keys = sorted(phrase_lookup, key=len, reverse=True)
        phrase_pattern = re.compile(
            r'(?<![A-Za-z0-9_])(?:'
            + '|'.join(re.escape(key) for key in keys)
            + r')(?![A-Za-z0-9_])',
            re.IGNORECASE,
        )

    terms = {
        str(key).lower(): str(value)
        for key, value in (data.get('terms') or {}).items()
    }
    symbols_data = data.get('symbols') or {}
    symbols = tuple(
        (str(source), str(symbols_data[source]))
        for source in sorted(symbols_data, key=lambda item: len(str(item)), reverse=True)
    )
    latin_data = data.get('latin') or {}
    latin = {
        'mode': str(latin_data.get('mode') or 'keep').lower(),
        'spell_max_length': int(latin_data.get('spell_max_length') or 0),
        'letter_names': {
            str(key).lower(): str(value)
            for key, value in (latin_data.get('letter_names') or {}).items()
        },
        'rules': tuple(
            (str(rule[0]), str(rule[1]))
            for rule in (latin_data.get('rules') or [])
            if isinstance(rule, (list, tuple)) and len(rule) >= 2
        ),
    }
    return {
        'phrase_pattern': phrase_pattern,
        'phrase_lookup': phrase_lookup,
        'terms': terms,
        'symbols': symbols,
        'latin': latin,
    }


@lru_cache(maxsize=32)
def _load_profile(language: str) -> dict[str, Any]:
    code = str(language or '').strip().lower().replace('_', '-')
    if not code:
        return _empty_profile()
    candidates = [code]
    base = code.split('-', 1)[0]
    if base != code:
        candidates.append(base)
    for candidate in candidates:
        if not re.fullmatch(r'[a-z0-9-]+', candidate):
            continue
        path = LOCALES_DIR / f'{candidate}.json'
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return _normalize_profile(data)
    return _empty_profile()


def _transliterate(word: str, rules: tuple[tuple[str, str], ...]) -> str:
    text = word.lower()
    out = []
    index = 0
    while index < len(text):
        matched = False
        for pattern, replacement in rules:
            if pattern and text.startswith(pattern, index):
                out.append(replacement)
                index += len(pattern)
                matched = True
                break
        if not matched:
            out.append(text[index])
            index += 1
    return ''.join(out)


def _convert_alpha(word: str, terms: dict[str, str],
                   latin: dict[str, Any]) -> str:
    lower = word.lower()
    if lower in terms:
        return terms[lower]
    mode = latin['mode']
    if mode == 'keep':
        return word
    spell_max = latin['spell_max_length']
    if mode == 'spell' or (spell_max > 0 and word.isupper() and len(word) <= spell_max):
        names = latin['letter_names']
        return ' '.join(names.get(char.lower(), char) for char in word)
    if mode == 'transliterate':
        return _transliterate(word, latin['rules']) or word
    return word


def _convert_segment(segment: str, terms: dict[str, str],
                     latin: dict[str, Any]) -> str:
    lower = segment.lower()
    if lower in terms:
        return terms[lower]
    parts = PIECE_RE.findall(segment)
    if not parts:
        return segment
    out = []
    for part in parts:
        if part.isdigit():
            out.append(part)
        else:
            out.append(_convert_alpha(part, terms, latin))
    return ' '.join(item for item in out if item)


def _convert_latin_token(token: str, profile: dict[str, Any]) -> str:
    terms = profile['terms']
    latin = profile['latin']
    if not terms and latin['mode'] == 'keep':
        return token
    lower = token.lower()
    if lower in terms:
        return terms[lower]
    converted = []
    for piece in SEPARATOR_RE.split(token):
        if not piece:
            continue
        if SEPARATOR_RE.fullmatch(piece):
            converted.append(' ')
        else:
            converted.append(_convert_segment(piece, terms, latin))
    return ' '.join(' '.join(converted).split())


def prepare_tts_text(text: str, language: str = 'ru') -> str:
    """Готовит текст к озвучке по профилю языка (`ru`, `en`, ...).

    Если профиль языка не найден, применяется только универсальная
    нормализация пробелов и пунктуации.
    """
    speech = re.sub(r'\s+', ' ', (text or '').strip())
    if not speech:
        return ''

    profile = _load_profile(language)
    pattern = profile['phrase_pattern']
    if pattern is not None:
        lookup = profile['phrase_lookup']
        speech = pattern.sub(
            lambda match: lookup.get(match.group(0).lower(), match.group(0)),
            speech,
        )

    for source, target in profile['symbols']:
        speech = speech.replace(source, target)

    speech = LATIN_TOKEN_RE.sub(
        lambda match: _convert_latin_token(match.group(0), profile),
        speech,
    )

    speech = re.sub(r'\s+', ' ', speech)
    speech = re.sub(r'\s+([,.;:!?])', r'\1', speech)
    speech = PUNCT_BEFORE_LETTER_RE.sub(r'\1 ', speech)
    return speech.strip()
