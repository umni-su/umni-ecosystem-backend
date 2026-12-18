#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from services.voice.normalization import VOICE_LANGUAGE, normalize_voice_text


PRESET_INTENTS = (
    {
        'code': 'voice.help',
        'title': 'Подсказка',
        'description': 'Что умеет голосовой помощник',
        'priority': 90,
        'phrases': (
            'что ты умеешь', 'что ты можешь', 'помощь', 'команды',
            'что можно спросить', 'справка', 'что умеешь',
        ),
    },
    {
        'code': 'presence.quiet',
        'title': 'Тихий режим',
        'description': 'Перевести зону в режим «тишина»',
        'priority': 80,
        'phrases': (
            'тихий режим', 'режим тишины', 'не беспокоить', 'не мешай',
            'тихо', 'включи тишину', 'перейди в тихий режим',
            'режим не беспокоить', 'сделай тихо',
        ),
    },
    {
        'code': 'presence.observe',
        'title': 'Обычный режим',
        'description': 'Перевести зону в режим наблюдения',
        'priority': 80,
        'phrases': (
            'обычный режим', 'режим наблюдения', 'включи наблюдение',
            'верни наблюдение', 'режим наблюдать', 'выйди из тихого режима',
            'включи обычный режим',
        ),
    },
    {
        'code': 'presence.summary',
        'title': 'Сводка зоны',
        'description': 'Рассказать, что происходит в зоне',
        'priority': 60,
        'phrases': (
            'что происходит', 'что сейчас', 'обстановка',
            'что на входе', 'что у входа', 'кто на входе', 'кто у входа',
            'что там', 'как дела на', 'что в зоне', 'что в комнате',
            'что происходит на', 'что происходит у', 'что сейчас на',
        ),
    },
)


def preset_intent_codes() -> list[str]:
    return [intent['code'] for intent in PRESET_INTENTS]
