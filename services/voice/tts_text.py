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

"""Подготовка текста для русского голоса Piper.

Piper с русской моделью плохо читает латиницу: английские названия устройств,
брендов, аббревиатуры и обозначения вроде WiFi/C1-TEST1/CO2 превращаются в
нечитаемую смесь. Перед синтезом переводим частые термины, транслитерируем
остальные латинские токены в кириллицу и заменяем символы/единицы на слова.
"""

import re

PHRASE_REPLACEMENTS = (
    (r'\bwi[\s-]?fi\s+temperature\s*&\s*humidity\s+sensor\b',
     'вайфай датчик температуры и влажности'),
    (r'\btemperature\s*&\s*humidity\s+sensor\b',
     'датчик температуры и влажности'),
    (r'\bwi[\s-]?fi\b', 'вайфай'),
    (r'\bva_temperature\b', 'температура'),
    (r'\bva_humidity\b', 'влажность'),
    (r'\btemp_current\b', 'текущая температура'),
    (r'\btemp_set\b', 'уставка температуры'),
    (r'\btemp_value_v2\b', 'температура цвета'),
    (r'\btemp_value\b', 'температура цвета'),
    (r'\bbright_value_v2\b', 'яркость'),
    (r'\bbright_value\b', 'яркость'),
    (r'\bcolour_data_v2\b', 'цвет'),
    (r'\bcolor_data_v2\b', 'цвет'),
    (r'\bcolour_data\b', 'цвет'),
    (r'\bcolor_data\b', 'цвет'),
    (r'\bwork_mode\b', 'режим работы'),
    (r'\bswitch_led\b', 'свет'),
    (r'\bbattery_percentage\b', 'заряд батареи'),
    (r'\bbattery_state\b', 'состояние батареи'),
    (r'\bntc\s+sensor\s+(\d+)\b', r'датчик температуры \1'),
    (r'\bsensor\s+(\d+)\b', r'сенсор \1'),
    (r'\boutput\s+(\d+)\s*\(port\s+(\d+)\)\b', r'выход \1, порт \2'),
    (r'\bco2\b', 'цэ о два'),
    (r'\bCO₂\b', 'цэ о два'),
)

WORD_MAP = {
    'wifi': 'вайфай',
    'temperature': 'температура',
    'humidity': 'влажность',
    'sensor': 'сенсор',
    'sensors': 'сенсоры',
    'output': 'выход',
    'outputs': 'выходы',
    'input': 'вход',
    'inputs': 'входы',
    'port': 'порт',
    'switch': 'переключатель',
    'light': 'свет',
    'led': 'лед',
    'camera': 'камера',
    'cameras': 'камеры',
    'device': 'устройство',
    'devices': 'устройства',
    'server': 'сервер',
    'smart': 'смарт',
    'smartlife': 'смартлайф',
    'home': 'дом',
    'mini': 'мини',
    'max': 'макс',
    'pro': 'про',
    'plus': 'плюс',
    'out': 'выход',
    'tuya': 'туя',
    'umni': 'умни',
    'test': 'тест',
    'room': 'комната',
    'hall': 'зал',
    'power': 'питание',
    'battery': 'батарея',
    'pressure': 'давление',
    'brightness': 'яркость',
    'color': 'цвет',
    'colour': 'цвет',
    'mode': 'режим',
    'temp': 'температура',
    'current': 'ток',
    'set': 'уставка',
    'value': 'значение',
    'data': 'данные',
    'ntc': 'эн тэ цэ',
    'trv': 'тэ эр вэ',
    'th': 'тэ ха',
    'usb': 'ю эс би',
    'ip': 'ай пи',
    'ok': 'окей',
    'gu10': 'джи ю десять',
    'e27': 'е двадцать семь',
    'gx53': 'джи икс пятьдесят три',
    'co2': 'цэ о два',
    'va': 'ва',
    'va_temperature': 'температура',
    'va_humidity': 'влажность',
    'sirius': 'сириус',
}

LETTER_NAMES = {
    'a': 'а', 'b': 'бэ', 'c': 'цэ', 'd': 'дэ', 'e': 'е', 'f': 'эф',
    'g': 'гэ', 'h': 'аш', 'i': 'и', 'j': 'джей', 'k': 'ка', 'l': 'эл',
    'm': 'эм', 'n': 'эн', 'o': 'о', 'p': 'пэ', 'q': 'кю', 'r': 'эр',
    's': 'эс', 't': 'тэ', 'u': 'у', 'v': 'вэ', 'w': 'вэ', 'x': 'икс',
    'y': 'игрек', 'z': 'зэд',
}

TRANSLIT_RULES = (
    ('shch', 'щ'), ('sch', 'щ'), ('sh', 'ш'), ('ch', 'ч'),
    ('th', 'т'), ('ph', 'ф'), ('kh', 'х'), ('zh', 'ж'),
    ('ts', 'ц'), ('ya', 'я'), ('yu', 'ю'), ('ye', 'е'),
    ('yo', 'ё'), ('jo', 'йо'), ('oo', 'у'), ('ee', 'и'),
    ('ea', 'и'), ('ai', 'ай'), ('ay', 'эй'), ('ey', 'ей'),
    ('oy', 'ой'), ('oi', 'ой'), ('ou', 'оу'), ('ow', 'оу'),
    ('qu', 'кв'), ('ck', 'к'), ('ng', 'нг'),
    ('a', 'а'), ('b', 'б'), ('c', 'к'), ('d', 'д'),
    ('e', 'е'), ('f', 'ф'), ('g', 'г'), ('h', 'х'),
    ('i', 'и'), ('j', 'дж'), ('k', 'к'), ('l', 'л'),
    ('m', 'м'), ('n', 'н'), ('o', 'о'), ('p', 'п'),
    ('q', 'к'), ('r', 'р'), ('s', 'с'), ('t', 'т'),
    ('u', 'у'), ('v', 'в'), ('w', 'в'), ('x', 'кс'),
    ('y', 'и'), ('z', 'з'),
)

WORD_TOKEN_RE = re.compile(r'[A-Za-z][A-Za-z0-9._-]*')


def _transliterate_english(word: str) -> str:
    """Простая английская транслитерация для названий и имён."""
    text = word.lower()
    out = []
    index = 0
    while index < len(text):
        if text[index] == 'c' and index + 1 < len(text) and text[index + 1] in 'eiy':
            out.append('с')
            index += 1
            continue
        for pattern, replacement in TRANSLIT_RULES:
            if text.startswith(pattern, index):
                out.append(replacement)
                index += len(pattern)
                break
        else:
            index += 1
    return ''.join(out)


def _convert_alpha(word: str) -> str:
    lower = word.lower()
    if lower in WORD_MAP:
        return WORD_MAP[lower]
    if word.isupper() and len(word) <= 4:
        return ' '.join(LETTER_NAMES.get(char.lower(), char) for char in word)
    translated = _transliterate_english(word)
    return translated or word


def _convert_segment(segment: str) -> str:
    if segment.lower() in WORD_MAP:
        return WORD_MAP[segment.lower()]
    parts = re.findall(r'[A-Za-z]+|\d+', segment)
    if not parts:
        return segment
    out = []
    for part in parts:
        if part.isdigit():
            out.append(part)
        else:
            out.append(_convert_alpha(part))
    return ' '.join(item for item in out if item)


def _convert_latin_token(match: re.Match) -> str:
    token = match.group(0)
    if token.lower() in WORD_MAP:
        return WORD_MAP[token.lower()]
    pieces = re.split(r'([._-]+)', token)
    converted = []
    for piece in pieces:
        if not piece:
            continue
        if re.fullmatch(r'[._-]+', piece):
            converted.append(' ')
        else:
            converted.append(_convert_segment(piece))
    return ' '.join(item for item in ' '.join(converted).split() if item)


def prepare_tts_text(text: str) -> str:
    """Преобразует текст ответа в удобочитаемый для русского Piper вид."""
    speech = (text or '').strip()
    if not speech:
        return ''
    speech = speech.replace('CO₂', 'цэ о два')
    for pattern, replacement in PHRASE_REPLACEMENTS:
        speech = re.sub(pattern, replacement, speech, flags=re.IGNORECASE)

    replacements = (
        ('°C', ' градусов Цельсия '),
        ('°С', ' градусов Цельсия '),
        ('°', ' градусов '),
        ('%', ' процентов '),
        ('&', ' и '),
        ('№', ' номер '),
        ('—', ', '),
        ('–', ', '),
        ('/', ', '),
    )
    for source, target in replacements:
        speech = speech.replace(source, target)

    speech = WORD_TOKEN_RE.sub(_convert_latin_token, speech)
    speech = re.sub(r'\s+', ' ', speech)
    speech = re.sub(r'\s+([,.;:!?])', r'\1', speech)
    speech = re.sub(r'([,.;!?])(?=[А-Яа-яЁёA-Za-z«])', r'\1 ', speech)
    return speech.strip()
