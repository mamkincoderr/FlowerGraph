<div align="center">

<img src="docs/img/icon.png" width="92" alt="FlowerGraph">

# FlowerGraph

**Самописец сигналов с микроконтроллера: COM-порт и Wi-Fi**

Пишет сутками прямо на диск, не теряет запись при сбое  
и показывает сутки так же быстро, как секунду.

<br>

<img src="https://img.shields.io/badge/version-0.8.0.0-7F2F3F?style=for-the-badge">
<img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-4A3A2E?style=for-the-badge">
<img src="https://img.shields.io/badge/Python-3.11%2B-637043?style=for-the-badge">
<img src="https://img.shields.io/badge/.fgd-.csv-.mat-.pgc-B24A5E?style=for-the-badge">

<br>

[Запуск](#запуск) ·
[Возможности](#возможности) ·
[Запись сутками](#запись-сутками) ·
[Навигация](#навигация) ·
[Протоколы](#протоколы) ·
[Python](#чтение-из-python) ·
[Сборка](#сборка) ·
[English](#english)

</div>

---

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/window_dark.png">
  <img src="docs/img/window.png" width="920" alt="Окно FlowerGraph: дорожки, обзор записи, измерения и спектр">
</picture>
</div>

---

## Возможности

| | |
|:--|:--|
| **Источники** | COM-порт: ASCII, COBS, mCOBS. Wi-Fi: FG-NET (UDP). Генератор, чтобы попробовать без железа |
| **Запись** | Все отсчёты сразу попадают в файл. Во время записи доступна вся история, а не последние секунды |
| **Графики** | Дорожка на единицу измерения, дорожка на канал, всё на одной шкале или наложением |
| **Измерения** | Минимум, максимум, среднее, RMS, СКО, размах, частота и разность на выделенном участке |
| **Спектр** | Гармоники и КНИ выделенного участка, линейная и логарифмическая шкала |
| **Усреднение** | При записи, на экране (среднее или RMS в окне) и при выгрузке в таблицу |
| **Поиск** | Переход ко времени, к метке, к разрыву связи, к месту, где сигнал пересёк уровень |
| **Выгрузка** | Вся запись или участок: `.fgd`, CSV для Excel, MATLAB `.mat`, `.pgc`, картинка |
| **Вид** | Светлая и тёмная тема, размер текста от 90 до 175 %, русский и английский |

---

## Запись сутками

Сутки шести каналов по 2850 отсчётов в секунду (246 млн строк) занимают 0,42 ГБ, без сжатия было бы 7,9 ГБ.
Такая запись открывается примерно за секунду, дальше любое место рисуется за сотые доли секунды, а измерения
за все 24 часа считаются по каждому отсчёту и тоже почти сразу. Размер зависит от сигнала: шум сжимается хуже.

- Принятое фиксируется на диске каждую секунду. Если программа упала или пропало питание, при следующем
  запуске запись восстановится сама.
- Каждый час начинается новый файл: `2026-12-29_11-32-59.fgd`, `…_02.fgd`, `…_03.fgd`. Открыть можно любой,
  программа покажет запись целиком.
- Можно хранить только последние часы или дни: старые файлы текущей записи удаляются.
- При пропаже связи программа подключается заново, а разрыв отмечает на графике.
- Если диск с записями отключился, запись продолжается в запасной папке.
- Компьютер во время записи не засыпает. Окно можно убрать, запись продолжится в фоне.

Длину файла, срок хранения, усреднение и папку задают в настройках. По умолчанию это `Документы\FlowerGraph`.

---

## Навигация

| Мышь | |
|:--|:--|
| Колесо | масштаб времени к указателю |
| Shift + колесо, правая кнопка | сдвиг по времени |
| Ctrl + колесо, колесо над осью | масштаб величины |
| Левая кнопка | выделить участок: измерения и спектр считаются по нему |
| Двойной щелчок | вписать по высоте, на выделенном участке — раскрыть его |
| Полоса обзора внизу | вся запись; рамку и её края можно тянуть |

| Клавиши | |
|:--|:--|
| `←` `→`, `PgUp` `PgDn`, `Home` `End` | сдвиг, страница, начало и конец |
| `+` `−`, `Ctrl+0`, `Backspace` | масштаб, вся запись, прежний вид |
| `M`, `Ctrl+←` `Ctrl+→` | поставить метку, перейти к соседней |
| `Ctrl+F`, `F3`, `Ctrl+G` | найти значение, найти далее, перейти ко времени |
| `Ctrl+R`, `F1` | начать или остановить запись, все клавиши |

---

## Протоколы

Микроконтроллер шлёт кадры в UART, FlowerGraph их рисует.

```
MCU ── UART ──►  FlowerGraph
                   ├─ ASCII    ±DDDDD.D + CR     текст, printf с MCU
                   ├─ COBS     int16…float32     CRC-16, счёт потерь
                   └─ mCOBS    пачка отсчётов    выше частота
```

| Протокол | Пакет | На 460 800 бод, 4 канала |
|:---------|:------|:-------------------------|
| **ASCII** | 8 байт на канал + CR | ~1 400 отсчётов/с |
| **COBS** | двоичный кадр + CRC | плотнее ASCII |
| **mCOBS** | несколько отсчётов в кадре | ещё выше |

Код на C для CH32V303 / CH32V307: **[FlowerGraph_Protocols.md](install/FlowerGraph_Protocols.md)**.
Протоколы с версии 0.7 не менялись, прошивки переделывать не нужно.

---

## Запуск

Windows 10 (1809 и новее) или 11, x64. Python не нужен.

1. Распаковать `FlowerGraph_0.8.0.0_portable.zip`.
2. Запустить `FlowerGraph.exe`. Папка `_internal` рядом с ним обязательна.
3. Нажать «Выбрать источник», затем «Запись».

SmartScreen иногда ругается на неподписанную программу: «Подробнее» → «Выполнить в любом случае».

При первом подключении по Wi-Fi Windows спросит, пускать ли FlowerGraph в сеть. Нажать «Разрешить», иначе данные
не дойдут. Если вопрос закрыли, разрешение включается в «Безопасность Windows», раздел «Брандмауэр и защита сети».

```
FlowerGraph.exe запись.fgd     открыть файл
FlowerGraph.exe --record       сразу писать с последнего источника
```

Записи версий 0.6 и 0.7 открываются как раньше, сами файлы при этом не меняются. Для старой версии новую
запись можно выгрузить: «Экспорт» → «FlowerGraph 0.7 и старше».

---

## Чтение из Python

Нужны исходники и `numpy`, Qt не нужен.

```python
from core.recording import open_recording

rec = open_recording('2026-12-29_11-32-59.fgd')      # остальные файлы записи найдутся сами
t, y = rec.read(100, 110, ['U выход', 'I выход'])    # с 100-й по 110-ю секунду; строка на отсчёт
print(rec.span(), [c.name for c in rec.channels])    # начало и конец в секундах, имена каналов
```

`read` кладёт участок в память целиком, поэтому сутки читайте кусками. Для MATLAB и SciPy удобнее выгрузка `.mat`:
в ней `t`, `y`, `names`, `units` и `start`.

---

## Сборка

```bat
git clone https://github.com/mamkincoderr/FlowerGraph.git
cd FlowerGraph
setup_venv.bat
.venv\Scripts\python.exe main.py
```

| Команда | Что делает |
|:--|:--|
| `install\build.bat` | папка, zip и установщик в `dist\v0.8.0.0` (установщик — если стоит Inno Setup 6) |
| `.venv\Scripts\python.exe -m unittest discover -s tests` | все тесты |

Сборка для Linux идёт на GitHub: [Build Linux Portable](https://github.com/mamkincoderr/FlowerGraph/actions).

---

## Как устроено

```mermaid
flowchart LR
  A["COM-порт, Wi-Fi, генератор"] --> B["приём"]
  B --> C["запись, раз в секунду"]
  C --> D[(".fgd: отсчёты и пирамида")]
  D --> E["выборка и рисование"]
  E --> F["окно"]
  D --> G["измерения, спектр, экспорт"]
```

Приём, запись, рисование и расчёты идут в своих потоках: долгий расчёт не задерживает ни график, ни приём.
График берёт данные из записи одинаково и на ходу, и после остановки.

Рядом с отсчётами в файле лежит пирамида. В ней для каждых 64 отсчётов хранятся минимум, максимум, среднее и СКО,
следующая ступень крупнее в 8 раз, и так далее. Поэтому сутки рисуются за то же время, что и секунда, а короткий
выброс виден при любом масштабе.

Файл `.fgd` — обычная база SQLite. Отсчёты сжаты без потерь, кусками по 8192 на канал.

```
main.py          запуск
core/            запись, файл .fgd, пирамида, спектр, экспорт — без Qt
plugins/         источники и формат .pgc
ui/              окно, график, панели
tests/           тесты
install/         сборка и описание протоколов
```

Нужны PySide6, numpy и pyserial.

---

## English

FlowerGraph is a signal recorder for microcontrollers: UART (ASCII, COBS, mCOBS) and Wi-Fi (UDP).

- Writes to disk for days without losing samples and recovers the file after a crash.
- A 24-hour recording opens in about a second and stays responsive at any zoom; short spikes never disappear.
- Measurements, spectrum with harmonics and THD, search, marks, averaging on recording, on screen and on export.
- Exports to CSV, MATLAB `.mat`, `.pgc` and pictures. Light and dark themes, English and Russian interface.

Run `FlowerGraph.exe` from the portable archive, or `python main.py` with the packages from `requirements.txt`.
On the first Wi-Fi connection allow FlowerGraph in the Windows firewall prompt, otherwise no data will arrive.
Frame formats with C code: [FlowerGraph_Protocols.md](install/FlowerGraph_Protocols.md) (in Russian).

---

<div align="center">

**FlowerGraph** v0.8.0.0

[Исходники](https://github.com/mamkincoderr/FlowerGraph)
·
[Релизы Linux](https://github.com/mamkincoderr/FlowerGraph-releases)
·
[Протоколы](install/FlowerGraph_Protocols.md)

`#datalogger` `#oscilloscope` `#uart` `#cobs` `#ch32` `#stm32` `#esp32` `#udp` `#fft` `#thd` `#pyside6` `#numpy` `#sqlite` `#самописец` `#осциллограф`

</div>
