"""Настройки программы: settings.json в профиле пользователя."""

import json
import logging
import os

from core.places import config_dir

log = logging.getLogger(__name__)


class Config:
    def __init__(self):
        self._path = config_dir() / 'settings.json'
        self._data: dict = {}
        self.load()

    def load(self):
        try:
            self._data = json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            # Испорченный файл откладывается в сторону, а не затирается молча.
            log.warning('настройки не прочитаны: %s', e)
            try:
                os.replace(self._path, self._path.with_suffix('.bad.json'))
            except OSError:
                pass

    def save(self):
        """Через временный файл: сбой посреди записи не оставит половину настроек."""
        temp = self._path.with_suffix('.tmp')
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temp, self._path)
        except OSError as e:
            log.warning('настройки не сохранены: %s', e)

    def get(self, *keys, default=None):
        node = self._data
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node

    def set(self, *keys, value):
        node = self._data
        for k in keys[:-1]:
            if not isinstance(node.get(k), dict):
                node[k] = {}
            node = node[k]
        node[keys[-1]] = value

    def add_recent_file(self, path: str):
        files = [f for f in self.get('recent_files', default=[]) if f != path]
        self._data['recent_files'] = [path, *files][:12]


config = Config()
