"""Язык интерфейса. Ключ — русская строка, для английского есть словарь."""

import locale

from core.lang_en import EN

_lang = 'ru'


def tr(text: str, kind: str = '') -> str:
    """kind — уточнение для словаря, когда одно русское слово переводится по-разному."""
    return EN.get(f'{text}|{kind}' if kind else text, text) if _lang == 'en' else text


def count(n: int, ru: str, en: str) -> str:
    """Число со словом: count(3, 'канал|канала|каналов', 'channel|channels')."""
    if _lang == 'en':
        one, many = en.split('|')
        return f'{n} {one if n == 1 else many}'
    one, few, many = ru.split('|')
    if n % 10 == 1 and n % 100 != 11:
        return f'{n} {one}'
    return f'{n} {few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many}'


def set_lang(lang: str):
    global _lang
    _lang = 'en' if lang == 'en' else 'ru'


def get_lang() -> str:
    return _lang


def system_lang() -> str:
    """Язык по системе: славянские — русский, остальные — английский."""
    code = (locale.getlocale()[0] or '').lower()
    return 'ru' if code[:2] in ('ru', 'uk', 'be') or code.startswith(('russian', 'ukrainian', 'belarusian')) else 'en'
