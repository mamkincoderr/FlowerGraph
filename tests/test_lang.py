"""Перевод: у каждой строки интерфейса есть английская, лишних и русских в словаре нет."""

import ast
import re
import unittest
from pathlib import Path

from core.i18n import count, set_lang, tr
from core.lang_en import EN

ROOT = Path(__file__).resolve().parent.parent
RUSSIAN = re.compile('[а-яё]', re.IGNORECASE)


def _name(node) -> str:
    return getattr(node.func, 'id', getattr(node.func, 'attr', ''))


def strings() -> dict:
    """Ключи словаря, которые спрашивает программа, и где они встречаются."""
    out = {}
    for path in [*ROOT.glob('core/*.py'), *ROOT.glob('ui/*.py')]:
        for n in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(n, ast.Call) and _name(n) == 'tr' and n.args and isinstance(n.args[0], ast.Constant):
                key = '|'.join(a.value for a in n.args)
                out.setdefault(key, f'{path.name}:{n.lineno}')
    return out


class LangTests(unittest.TestCase):
    def tearDown(self):
        set_lang('ru')

    def test_every_string_is_translated(self):
        missing = [f'{where} {key!r}' for key, where in strings().items() if RUSSIAN.search(key) and key not in EN]
        self.assertEqual(missing, [])

    def test_nothing_left_over(self):
        # Эти строки приходят переменной: единицы размера и вид источника.
        known = set(strings()) | {'Б', 'КБ', 'МБ', 'ГБ', 'Генератор'}
        self.assertEqual([k for k in EN if k not in known], [])
        self.assertEqual([v for v in EN.values() if RUSSIAN.search(v)], [])

    def test_placeholders_match(self):
        self.assertEqual([k for k, v in EN.items() if k.count('{}') != v.count('{}')], [])

    def test_meaning_and_numbers(self):
        self.assertEqual(tr('Запись'), 'Запись')
        self.assertEqual(tr('Запись', 'идёт'), 'Запись')
        self.assertEqual([count(n, 'канал|канала|каналов', '') for n in (1, 3, 5, 11, 21, 112)],
                         ['1 канал', '3 канала', '5 каналов', '11 каналов', '21 канал', '112 каналов'])
        set_lang('en')
        self.assertEqual((tr('Запись'), tr('Запись', 'идёт')), ('Record', 'Recording'))
        self.assertEqual((count(1, '', 'channel|channels'), count(2, '', 'channel|channels')), ('1 channel', '2 channels'))


if __name__ == '__main__':
    unittest.main()
