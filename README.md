<div align="center">

<img src="docs/img/hero.webp" width="100%" alt="FlowerGraph: самописец сигналов, signal recorder, 信号记录仪">

<a href="https://github.com/mamkincoderr/FlowerGraph/releases/latest"><img src="https://img.shields.io/badge/Скачать%20·%20Download%20·%20下载-Windows%20x64-5A5C8F?style=for-the-badge&labelColor=3F4163" height="36" alt="Скачать, Download, 下载"></a>

<a href="https://github.com/mamkincoderr/FlowerGraph/releases"><img src="https://img.shields.io/github/v/release/mamkincoderr/FlowerGraph?label=version&color=7F2F3F" alt="version"></a>
<a href="https://github.com/mamkincoderr/FlowerGraph/releases"><img src="https://img.shields.io/github/downloads/mamkincoderr/FlowerGraph/total?color=B24A5E" alt="downloads"></a>
<a href="https://hits.sh/github.com/mamkincoderr/FlowerGraph/"><img src="https://hits.sh/github.com/mamkincoderr/FlowerGraph.svg?view=today-total&label=visits&color=637043" alt="visits"></a>
<a href="https://github.com/mamkincoderr/FlowerGraph/stargazers"><img src="https://img.shields.io/github/stars/mamkincoderr/FlowerGraph?color=4A3A2E" alt="stars"></a>
<a href="https://github.com/mamkincoderr/FlowerGraph/commits/main"><img src="https://img.shields.io/github/last-commit/mamkincoderr/FlowerGraph?color=4A3A2E" alt="last commit"></a>
<img src="https://img.shields.io/badge/Python-3.11%2B-637043" alt="Python 3.11+">
<img src="https://img.shields.io/badge/Qt-PySide6-637043" alt="PySide6">

**[Русский](#русский)** · **[English](#english)** · **[中文](#中文)**

</div>

> **Signal recorder for microcontrollers.** UART and Wi-Fi in, days of data straight to disk, any zoom from 24 hours
> down to a millisecond, and a file that survives a crash.

---

## Русский

FlowerGraph записывает сигналы с микроконтроллера и тут же их показывает. Данные приходят по UART или Wi-Fi и сразу
ложатся в файл, поэтому запись может идти сутками, а посмотреть можно любое её место, не
останавливая.

<img src="docs/img/zoom_ru.gif" width="100%" alt="Приближение от суток до 200 миллисекунд, выделение участка, измерения и спектр">

<sub>Одна запись: 24 часа, 171 млн отсчётов на канал, 432 МБ. Колесо мыши доводит от суток до выброса в 14:37:21.
Сигналы на картинках искусственные.</sub>

### Возможности

| | |
|:--|:--|
| **Источники** | COM-порт: ASCII, COBS, mCOBS. Wi-Fi: FG-NET (UDP). Генератор, чтобы попробовать без железа |
| **Проверка источника** | До записи видны состав кадра, пришедшие байты, значения, ошибки и потери |
| **Запись** | Все отсчёты попадают в файл. Во время записи доступна вся история, а не последние секунды |
| **Графики** | Дорожка на единицу измерения, дорожка на канал, всё на одной шкале или наложением |
| **Измерения** | Минимум, максимум, среднее, RMS, СКО, размах, частота и разность на выделенном участке |
| **Спектр** | Гармоники и КНИ выделенного участка, линейная и логарифмическая шкала |
| **Усреднение** | При записи, на экране (среднее или RMS в окне) и при выгрузке |
| **Поиск** | Переход ко времени, к метке, к разрыву связи, к месту, где сигнал пересёк уровень |
| **Выгрузка** | Вся запись или участок: `.fgd`, CSV для Excel, MATLAB `.mat`, `.pgc`, картинка |
| **Вид** | Светлая и тёмная тема, размер текста от 90 до 175 %, русский и английский |

### Измерения и спектр

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/event_ru_dark.webp">
  <img src="docs/img/event_ru_light.webp" width="100%" alt="Выделенный участок: таблица измерений и спектр с гармониками">
</picture>

Выделите участок левой кнопкой мыши. Таблица и спектр считаются по каждому отсчёту участка, а не по точкам на экране.

<table>
<tr><th width="50%">Поиск по уровню</th><th width="50%">Выгрузка</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/find_ru_dark.webp">
  <img src="docs/img/find_ru_light.webp" width="100%" alt="Поиск места, где напряжение выше 350 В">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/export_ru_dark.webp">
  <img src="docs/img/export_ru_light.webp" width="100%" alt="Окно выгрузки в CSV">
</picture></td></tr>
</table>

### Запись сутками

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/day_ru_dark.webp">
  <img src="docs/img/day_ru_light.webp" width="100%" alt="Сутки записи на одном экране">
</picture>

- Принятое фиксируется на диске каждую секунду. Если программа упала или пропало питание, при следующем запуске
  запись восстановится сама.
- Каждый час начинается новый файл. Открыть можно любой, программа покажет запись целиком.
- Можно хранить только последние часы или дни: старые файлы текущей записи удаляются.
- При пропаже связи программа подключается заново, а разрыв отмечает на графике.
- Если диск с записями отключился, запись продолжается в запасной папке.
- Компьютер во время записи не засыпает. Окно можно убрать, запись продолжится в фоне.

```mermaid
flowchart LR
  R(["Запись"]) -->|нет данных| L["Связь пропала"]
  L -->|подключилась сама, разрыв отмечен| R
  R -->|питание, падение| C["Сбой или выключение"]
  C -->|следующий запуск собирает файл| E(["Готовая запись"])
  R -->|Стоп| E
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

Файлы лежат в `Документы\FlowerGraph`. Папку, длину файла, срок хранения и усреднение меняют в настройках.
Прежние записи собраны в одном списке:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/library_ru_dark.webp">
  <img src="docs/img/library_ru_light.webp" width="100%" alt="Список всех записей">
</picture>

### Навигация

| Мышь | |
|:--|:--|
| Колесо | масштаб времени к указателю |
| Shift + колесо, правая кнопка | сдвиг по времени |
| Ctrl + колесо, колесо над осью | масштаб величины |
| Левая кнопка | выделить участок |
| Двойной щелчок | вписать по высоте, на выделенном участке — раскрыть его |
| Полоса обзора внизу | вся запись; рамку и её края можно тянуть |

<details>
<summary>Клавиши</summary>

| Клавиши | |
|:--|:--|
| `←` `→`, `PgUp` `PgDn`, `Home` `End` | сдвиг, страница, начало и конец |
| `+` `−`, `Ctrl+0`, `Backspace` | масштаб, вся запись, прежний вид |
| `M`, `Ctrl+←` `Ctrl+→` | поставить метку, перейти к соседней |
| `Ctrl+F`, `F3`, `Ctrl+G` | найти значение, найти далее, перейти ко времени |
| `Ctrl+R`, `F1` | начать или остановить запись, все клавиши |

</details>

### Запуск

Windows 10 (1809 и новее) или 11, x64. Python не нужен.

1. Скачать архив `FlowerGraph_…_windows.zip` со страницы [последнего выпуска](https://github.com/mamkincoderr/FlowerGraph/releases/latest) и распаковать.
2. Запустить `FlowerGraph.exe`. Папка `_internal` рядом с ним обязательна.
3. Нажать «Выбрать источник», затем «Запись».

Программа не подписана, поэтому SmartScreen может её остановить: «Подробнее» → «Выполнить в любом случае».
При первом подключении по Wi-Fi Windows спросит, пускать ли FlowerGraph в сеть. Нажмите «Разрешить», иначе данные не
дойдут.

```
FlowerGraph.exe запись.fgd     открыть файл
FlowerGraph.exe --record       сразу писать с последнего источника
```

Записи версий 0.6 и 0.7 открываются, сами файлы при этом не меняются. Сборки 1.0 под Linux пока нет, последняя —
[0.7.5.2](https://github.com/mamkincoderr/FlowerGraph/releases/tag/v0.7.5.2).

### Протоколы

| Протокол | Пакет | Когда брать |
|:--|:--|:--|
| **ASCII** | 8 байт на канал + CR, обычный `printf` | быстро проверить; около 1400 отсчётов/с на 460 800 бод, 4 канала |
| **COBS** | двоичный кадр, `int16`…`float32`, CRC-16 | нужна проверка целости и счёт потерь |
| **mCOBS** | несколько отсчётов в одном кадре | нужна частота выше |
| **FG-NET** | UDP по Wi-Fi | устройство без провода |

**ASCII.** Кадр собирает одна строка `printf`, значения от −9999,9 до 9999,9:

```c
printf("%07.1f %07.1f %07.1f \r", u, i, t);
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-ascii_ru_dark.webp">
  <img src="docs/img/frame-ascii_ru_light.webp" width="620" alt="Кадр ASCII: три канала по 8 символов и CR">
</picture>

**COBS.** Числа двоичные. По COUNT видны потерянные кадры, по CRC-16 — испорченные:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-cobs_ru_dark.webp">
  <img src="docs/img/frame-cobs_ru_light.webp" width="620" alt="Кадр COBS: код COBS, COUNT, три канала int16, CRC-16, байт 0x00">
</picture>

**mCOBS.** Несколько отсчётов с общими COUNT и CRC-16. В этом примере порт на той же скорости передаёт в полтора раза больше отсчётов:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-mcobs_ru_dark.webp">
  <img src="docs/img/frame-mcobs_ru_light.webp" width="620" alt="Кадр mCOBS: четыре отсчёта по три канала с общими COUNT и CRC-16">
</picture>

Описание кадров и код на C для CH32V303 / CH32V307: **[FlowerGraph_Protocols.md](install/FlowerGraph_Protocols.md)**.
Протоколы с версии 0.7 не менялись, прошивки переделывать не нужно.

### Проверка источника

Кнопка «Проверить» в окне источника показывает принятые кадры ещё до записи: байты каждого поля и под ними значение.
Цвета те же, что на рисунке кадра и потом на графике.

<table>
<tr><th width="50%">Настройки подошли</th><th width="50%">Забыты COUNT и CRC-16</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/check_ru_dark.webp">
  <img src="docs/img/check_ru_light.webp" width="100%" alt="Окно источника: принятые кадры COBS байтами и значениями">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/wrong_ru_dark.webp">
  <img src="docs/img/wrong_ru_light.webp" width="100%" alt="Окно источника подсказывает, что в кадрах есть COUNT и CRC-16">
</picture></td></tr>
</table>

У ошибочного кадра написано, что в нём не так. Если поменять тип чисел или флажки, те же кадры сразу разложатся заново.

### Чтение из Python

```python
from core.recording import open_recording

rec = open_recording('2026-12-29_11-32-59.fgd')      # остальные файлы записи найдутся сами
t, y = rec.read(100, 110, ['U сети', 'I нагрузки'])  # с 100-й по 110-ю секунду
print(rec.span(), [c.name for c in rec.channels])    # начало и конец, имена каналов
```

Нужны исходники и `numpy`, Qt не нужен. `read` кладёт участок в память целиком, поэтому сутки читайте кусками.
Для MATLAB и SciPy удобнее выгрузка `.mat`.

### Как устроено

```mermaid
flowchart LR
  A["COM-порт, Wi-Fi, генератор"] --> B["приём"] --> C["запись, раз в секунду"] --> D[(".fgd: отсчёты и пирамида")]
  D --> E["выборка и рисование"] --> F["окно"]
  D --> G["измерения, спектр, выгрузка"]
```

Приём, запись, рисование и расчёты идут в своих потоках: долгий расчёт не задерживает ни график, ни приём. График
берёт данные из файла одинаково и на ходу, и после остановки.

```mermaid
flowchart LR
  A["отсчёты"] --> B["мин, макс, среднее и СКО каждых 64 отсчётов"] --> C["каждых 512"] --> D["каждых 4096 и так далее"]
  D -.-> E(["экран берёт подходящую ступень"])
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

Рядом с отсчётами в файле лежит пирамида: каждая следующая ступень в 8 раз крупнее. На экран попадает ступень под
нужный масштаб, поэтому сутки рисуются за то же время, что и секунда, а короткий выброс виден при любом масштабе.

Файл `.fgd` — обычная база SQLite. Отсчёты сжаты без потерь, кусками по 8192 на канал.

### Что измерено

| Проверка | Итог |
|:--|:--|
| Сутки, 6 каналов по 2850 отсчётов/с, записаны ускоренно | 246 млн строк, 419 МБ, потерь нет |
| Показ любого места этих суток | до 0,02 с |
| Измерения сразу за 24 часа | 0,03 с |
| Запись 90 минут подряд, 10 кГц × 6 каналов | 54,1 млн строк, разрывов нет |
| Программа убита во время записи | запись восстановлена |
| Запись из 600 файлов | открывается за 0,5 с |

Размер зависит от сигнала: шум сжимается хуже. Приём с COM-порта проверен через виртуальный порт, на настоящем
кабеле в Windows — ещё нет. Если что-то не так, напишите в [Issues](https://github.com/mamkincoderr/FlowerGraph/issues).

### Сборка

```bat
git clone https://github.com/mamkincoderr/FlowerGraph.git
cd FlowerGraph
setup_venv.bat
.venv\Scripts\python.exe main.py                               :: запуск из исходников
.venv\Scripts\python.exe -m unittest discover -s tests         :: тесты
install\build.bat                                              :: папка и zip в dist
```

`#datalogger` `#oscilloscope` `#signal-recorder` `#uart` `#serial-plotter` `#cobs` `#udp` `#ch32` `#stm32` `#esp32` `#fft` `#thd` `#time-series` `#sqlite` `#numpy` `#pyside6` `#matlab` `#самописец` `#осциллограф`

---

## English

FlowerGraph records signals from a microcontroller and plots them as they arrive. Data comes in over UART or Wi-Fi and
goes straight to a file, so a recording can run for days while you look at any part of it without stopping.

<img src="docs/img/zoom_en.gif" width="100%" alt="Zooming from 24 hours to 200 milliseconds, selecting a range, measurements and spectrum">

<sub>One recording: 24 hours, 171 million samples per channel, 432 MB. The mouse wheel takes you from the whole day to
the spike at 14:37:21. The signals in the pictures are synthetic.</sub>

### Features

| | |
|:--|:--|
| **Sources** | Serial port: ASCII, COBS, mCOBS. Wi-Fi: FG-NET (UDP). A generator to try it without hardware |
| **Source test** | Before recording you see the frame layout, the bytes received, the values, errors and losses |
| **Recording** | Every sample goes to the file. The whole history is available while recording, not just the last seconds |
| **Plots** | A lane per unit, a lane per channel, one common scale, or overlay |
| **Measurements** | Min, max, mean, RMS, standard deviation, peak-to-peak, frequency and difference over a selected range |
| **Spectrum** | Harmonics and THD of the selected range, linear and logarithmic scale |
| **Averaging** | While recording, on screen (moving mean or RMS) and on export |
| **Search** | Jump to a time, a mark, a lost connection, or the point where a signal crossed a level |
| **Export** | The whole recording or a range: `.fgd`, CSV for Excel, MATLAB `.mat`, `.pgc`, picture |
| **Look** | Light and dark themes, text size from 90 to 175 %, English and Russian |

### Measurements and spectrum

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/event_en_dark.webp">
  <img src="docs/img/event_en_light.webp" width="100%" alt="Selected range with a measurement table and a spectrum with harmonics">
</picture>

Select a range with the left mouse button. The table and the spectrum use every sample in the range, not the points on
the screen.

<table>
<tr><th width="50%">Search by level</th><th width="50%">Export</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/find_en_dark.webp">
  <img src="docs/img/find_en_light.webp" width="100%" alt="Searching for the point where the voltage is above 350 V">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/export_en_dark.webp">
  <img src="docs/img/export_en_light.webp" width="100%" alt="CSV export window">
</picture></td></tr>
</table>

### Recording for days

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/day_en_dark.webp">
  <img src="docs/img/day_en_light.webp" width="100%" alt="24 hours on one screen">
</picture>

- Received data is committed to disk every second. After a crash or a power failure the recording is repaired the next
  time the program starts.
- A new file starts every hour. Open any of them and the program shows the whole recording.
- You can keep only the last hours or days: older files of the current recording are deleted.
- When the connection drops, the program reconnects and marks the gap on the plot.
- If the disk with recordings disappears, recording continues in a spare folder.
- The computer does not go to sleep while recording. The window can be hidden, recording goes on in the background.

```mermaid
flowchart LR
  R(["Recording"]) -->|no data| L["Connection lost"]
  L -->|reconnected, gap marked| R
  R -->|power, crash| C["Crash or power loss"]
  C -->|repaired on the next start| E(["Finished recording"])
  R -->|Stop| E
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

Files are stored in `Documents\FlowerGraph`. The folder, file length, retention and averaging are in the settings.
All earlier recordings are in one list:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/library_en_dark.webp">
  <img src="docs/img/library_en_light.webp" width="100%" alt="List of all recordings">
</picture>

### Navigation

| Mouse | |
|:--|:--|
| Wheel | zoom time around the pointer |
| Shift + wheel, right button | move along time |
| Ctrl + wheel, wheel over the axis | zoom the value scale |
| Left button | select a range |
| Double click | fit the height; on a selected range, expand it |
| Overview strip at the bottom | the whole recording; drag the frame or its edges |

<details>
<summary>Keyboard</summary>

| Keys | |
|:--|:--|
| `←` `→`, `PgUp` `PgDn`, `Home` `End` | move, page, start and end |
| `+` `−`, `Ctrl+0`, `Backspace` | zoom, whole recording, previous view |
| `M`, `Ctrl+←` `Ctrl+→` | add a mark, go to the next one |
| `Ctrl+F`, `F3`, `Ctrl+G` | find a value, find next, go to a time |
| `Ctrl+R`, `F1` | start or stop recording, all keys |

</details>

### Getting started

Windows 10 (1809 or later) or 11, x64. Python is not required.

1. Download `FlowerGraph_…_windows.zip` from the [latest release](https://github.com/mamkincoderr/FlowerGraph/releases/latest) and unpack it.
2. Run `FlowerGraph.exe`. The `_internal` folder must stay next to it.
3. Press “Choose a source”, then “Record”.

The program is not signed, so SmartScreen may stop it: “More info” → “Run anyway”. On the first Wi-Fi connection Windows
asks whether to let FlowerGraph use the network. Press “Allow”, otherwise no data will arrive.

```
FlowerGraph.exe recording.fgd     open a file
FlowerGraph.exe --record          start recording from the last source
```

Recordings made by versions 0.6 and 0.7 open as they are and are not modified. There is no Linux build of 1.0 yet, the
latest one is [0.7.5.2](https://github.com/mamkincoderr/FlowerGraph/releases/tag/v0.7.5.2).

### Protocols

| Protocol | Packet | When to use |
|:--|:--|:--|
| **ASCII** | 8 bytes per channel + CR, plain `printf` | a quick check; about 1400 samples/s at 460 800 baud, 4 channels |
| **COBS** | binary frame, `int16`…`float32`, CRC-16 | integrity check and loss counting |
| **mCOBS** | several samples in one frame | higher sample rates |
| **FG-NET** | UDP over Wi-Fi | a device without a cable |

**ASCII.** One `printf` line makes the frame, values from −9999.9 to 9999.9:

```c
printf("%07.1f %07.1f %07.1f \r", u, i, t);
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-ascii_en_dark.webp">
  <img src="docs/img/frame-ascii_en_light.webp" width="620" alt="ASCII frame: three channels of 8 characters and CR">
</picture>

**COBS.** Binary numbers. COUNT reveals lost frames, CRC-16 reveals damaged ones:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-cobs_en_dark.webp">
  <img src="docs/img/frame-cobs_en_light.webp" width="620" alt="COBS frame: COBS code, COUNT, three int16 channels, CRC-16, byte 0x00">
</picture>

**mCOBS.** Several samples share one COUNT and one CRC-16. In this example the same baud rate carries 1.5 times as many samples per second:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-mcobs_en_dark.webp">
  <img src="docs/img/frame-mcobs_en_light.webp" width="620" alt="mCOBS frame: four samples of three channels with shared COUNT and CRC-16">
</picture>

Frame formats with C code for CH32V303 / CH32V307:
**[FlowerGraph_Protocols.md](install/FlowerGraph_Protocols.md)** (in Russian). The protocols have not changed since 0.7.

### Source test

The Test button in the source window shows received frames before you start recording: the bytes of every field and the
value below them. The colors match the frame picture and, later, the plot.

<table>
<tr><th width="50%">Settings are right</th><th width="50%">COUNT and CRC-16 forgotten</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/check_en_dark.webp">
  <img src="docs/img/check_en_light.webp" width="100%" alt="Source window: received COBS frames as bytes and values">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/wrong_en_dark.webp">
  <img src="docs/img/wrong_en_light.webp" width="100%" alt="Source window tells that the frames contain COUNT and CRC-16">
</picture></td></tr>
</table>

A bad frame says what is wrong with it. Change the number type or the check boxes, and the same frames are decoded again
at once.

### Reading from Python

```python
from core.recording import open_recording

rec = open_recording('2026-12-29_11-32-59.fgd')      # the other files are found automatically
t, y = rec.read(100, 110, ['Mains U', 'Load I'])     # from second 100 to second 110
print(rec.span(), [c.name for c in rec.channels])    # start and end, channel names
```

You need the sources and `numpy`, but not Qt. `read` loads the whole range into memory, so read a day in pieces. For
MATLAB and SciPy the `.mat` export is easier.

### How it works

```mermaid
flowchart LR
  A["serial port, Wi-Fi, generator"] --> B["receiving"] --> C["writing, once a second"] --> D[(".fgd: samples and pyramid")]
  D --> E["fetching and drawing"] --> F["window"]
  D --> G["measurements, spectrum, export"]
```

Receiving, writing, drawing and calculations run in separate threads: a long calculation delays neither the plot nor the
input. The plot reads the file the same way during recording and afterwards.

```mermaid
flowchart LR
  A["samples"] --> B["min, max, mean and deviation of every 64 samples"] --> C["of every 512"] --> D["of every 4096 and so on"]
  D -.-> E(["the screen takes the level it needs"])
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

A pyramid is stored next to the samples: each level is 8 times coarser than the one below. The screen takes the level that
fits the zoom, so a day is drawn as fast as a second, and a short spike stays visible at any zoom.

An `.fgd` file is a plain SQLite database. Samples are compressed without loss, in chunks of 8192 per channel.

### Measured

| Check | Result |
|:--|:--|
| 24 hours, 6 channels at 2850 samples/s, recorded at accelerated speed | 246 million rows, 419 MB, nothing lost |
| Showing any part of that day | up to 0.02 s |
| Measurements over all 24 hours | 0.03 s |
| 90 minutes in real time, 10 kHz × 6 channels | 54.1 million rows, no gaps |
| Program killed while recording | recording repaired |
| Recording of 600 files | opens in 0.5 s |

The size depends on the signal: noise compresses worse. The serial input was tested through a virtual port and not
yet with a real cable on Windows. If something is wrong, please open an [issue](https://github.com/mamkincoderr/FlowerGraph/issues).

### Building

```bat
git clone https://github.com/mamkincoderr/FlowerGraph.git
cd FlowerGraph
setup_venv.bat
.venv\Scripts\python.exe main.py                               :: run from sources
.venv\Scripts\python.exe -m unittest discover -s tests         :: tests
install\build.bat                                              :: folder and zip in dist
```

`#datalogger` `#oscilloscope` `#signal-recorder` `#uart` `#serial-plotter` `#cobs` `#udp` `#ch32` `#stm32` `#esp32` `#fft` `#thd` `#time-series` `#sqlite` `#numpy` `#pyside6` `#matlab`

---

## 中文

FlowerGraph 记录来自单片机的信号，并实时显示波形。数据通过 UART 或 Wi-Fi 接收后直接写入文件，因此可以连续记录数天，
并且无需停止记录就能查看任意时段。

<img src="docs/img/zoom_en.gif" width="100%" alt="从 24 小时放大到 200 毫秒，选择区间，查看测量值和频谱">

<sub>同一份记录：24 小时，每通道 1.71 亿个采样点，432 MB。用鼠标滚轮即可从整天放大到 14:37:21 处的尖峰。
图中信号为模拟数据。</sub>

### 功能

| | |
|:--|:--|
| **数据源** | 串口：ASCII、COBS、mCOBS。Wi-Fi：FG-NET（UDP）。内置信号发生器，无需硬件即可试用 |
| **数据源测试** | 开始记录前即可看到帧结构、收到的字节、数值、错误和丢包 |
| **记录** | 所有采样点都写入文件。记录过程中可查看全部历史，而不只是最近几秒 |
| **波形** | 按单位分栏、按通道分栏、共用刻度或叠加显示 |
| **测量** | 所选区间的最小值、最大值、平均值、有效值、标准差、峰峰值、频率和差值 |
| **频谱** | 所选区间的谐波和 THD，线性或对数刻度 |
| **平均** | 记录时、屏幕上（滑动平均或有效值）以及导出时 |
| **查找** | 跳转到指定时间、标记、断线处，或信号越过某一电平的位置 |
| **导出** | 整份记录或某一区间：`.fgd`、CSV（Excel）、MATLAB `.mat`、`.pgc`、图片 |
| **界面** | 浅色和深色主题，文字大小 90–175 %，界面语言为英语和俄语 |

### 测量与频谱

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/event_en_dark.webp">
  <img src="docs/img/event_en_light.webp" width="100%" alt="所选区间的测量表和带谐波的频谱">
</picture>

用鼠标左键选择区间。表格和频谱使用区间内的每一个采样点计算，而不是屏幕上的点。

<table>
<tr><th width="50%">按电平查找</th><th width="50%">导出</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/find_en_dark.webp">
  <img src="docs/img/find_en_light.webp" width="100%" alt="查找电压高于 350 V 的位置">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/export_en_dark.webp">
  <img src="docs/img/export_en_light.webp" width="100%" alt="导出 CSV 的窗口">
</picture></td></tr>
</table>

### 连续记录数天

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/day_en_dark.webp">
  <img src="docs/img/day_en_light.webp" width="100%" alt="一屏显示 24 小时">
</picture>

- 接收到的数据每秒写入磁盘一次。程序崩溃或断电后，下次启动时会自动修复记录。
- 每小时新建一个文件。打开其中任意一个，程序都会显示完整记录。
- 可以只保留最近几小时或几天：当前记录中较早的文件会被删除。
- 连接中断后程序会自动重连，并在波形上标出中断。
- 如果存放记录的磁盘断开，记录会在备用文件夹中继续。
- 记录期间电脑不会进入睡眠。窗口可以隐藏，记录在后台继续。

```mermaid
flowchart LR
  R(["记录中"]) -->|没有数据| L["连接中断"]
  L -->|自动重连并标出中断| R
  R -->|断电或崩溃| C["崩溃或断电"]
  C -->|下次启动时修复| E(["完整的记录"])
  R -->|停止| E
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

文件保存在 `Documents\FlowerGraph`。文件夹、单个文件时长、保留期限和平均方式可在设置中修改。所有记录都在同一个列表中：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/library_en_dark.webp">
  <img src="docs/img/library_en_light.webp" width="100%" alt="全部记录列表">
</picture>

### 操作

| 鼠标 | |
|:--|:--|
| 滚轮 | 以指针为中心缩放时间 |
| Shift + 滚轮，右键拖动 | 沿时间轴移动 |
| Ctrl + 滚轮，在坐标轴上滚动 | 缩放数值刻度 |
| 左键拖动 | 选择区间 |
| 双击 | 自动适应高度；在所选区间上双击则展开该区间 |
| 底部概览条 | 显示整份记录；可拖动选框及其边缘 |

<details>
<summary>快捷键</summary>

| 按键 | |
|:--|:--|
| `←` `→`，`PgUp` `PgDn`，`Home` `End` | 移动、翻页、开头和结尾 |
| `+` `−`，`Ctrl+0`，`Backspace` | 缩放、整份记录、上一个视图 |
| `M`，`Ctrl+←` `Ctrl+→` | 添加标记、跳到相邻标记 |
| `Ctrl+F`，`F3`，`Ctrl+G` | 查找数值、查找下一个、跳转到时间 |
| `Ctrl+R`，`F1` | 开始或停止记录、全部快捷键 |

</details>

### 开始使用

Windows 10（1809 及以上）或 11，x64。无需安装 Python。

1. 从[最新版本](https://github.com/mamkincoderr/FlowerGraph/releases/latest)下载 `FlowerGraph_…_windows.zip` 并解压。
2. 运行 `FlowerGraph.exe`。`_internal` 文件夹必须与它放在一起。
3. 点击 “Choose a source”，然后点击 “Record”。

程序没有数字签名，SmartScreen 可能会拦截：点击“更多信息”→“仍要运行”。首次通过 Wi-Fi 连接时，Windows 会询问是否允许
FlowerGraph 访问网络，请点击“允许”，否则收不到数据。

```
FlowerGraph.exe recording.fgd     打开文件
FlowerGraph.exe --record          直接从上次的数据源开始记录
```

0.6 和 0.7 版本的记录可以直接打开，原文件不会被修改。1.0 暂时没有 Linux 版本，最新的 Linux 版本是
[0.7.5.2](https://github.com/mamkincoderr/FlowerGraph/releases/tag/v0.7.5.2)。

### 协议

| 协议 | 数据包 | 适用场合 |
|:--|:--|:--|
| **ASCII** | 每通道 8 字节 + CR，普通 `printf` | 快速检查；460 800 波特、4 通道时约 1400 点/秒 |
| **COBS** | 二进制帧，`int16`…`float32`，CRC-16 | 需要校验和丢包统计 |
| **mCOBS** | 一帧包含多个采样点 | 需要更高的采样率 |
| **FG-NET** | 基于 Wi-Fi 的 UDP | 无线设备 |

**ASCII。** 一行 `printf` 即可生成一帧，数值范围 −9999.9 到 9999.9：

```c
printf("%07.1f %07.1f %07.1f \r", u, i, t);
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-ascii_en_dark.webp">
  <img src="docs/img/frame-ascii_en_light.webp" width="620" alt="ASCII 帧：三个通道，每个 8 个字符，结尾 CR">
</picture>

**COBS。** 数据为二进制。COUNT 用于发现丢帧，CRC-16 用于发现损坏的帧：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-cobs_en_dark.webp">
  <img src="docs/img/frame-cobs_en_light.webp" width="620" alt="COBS 帧：COBS 码、COUNT、三个 int16 通道、CRC-16、字节 0x00">
</picture>

**mCOBS。** 多个采样点共用一个 COUNT 和一个 CRC-16，本例中相同波特率下每秒采样数提高到 1.5 倍：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/frame-mcobs_en_dark.webp">
  <img src="docs/img/frame-mcobs_en_light.webp" width="620" alt="mCOBS 帧：四个采样点，每个三个通道，共用 COUNT 和 CRC-16">
</picture>

帧格式说明和 CH32V303 / CH32V307 的 C 代码：**[FlowerGraph_Protocols.md](install/FlowerGraph_Protocols.md)**（俄语）。
协议自 0.7 版起没有变化。

### 数据源测试

数据源窗口中的 Test 按钮在开始记录之前就能显示收到的帧：每个字段的字节，下方是对应的数值。颜色与帧结构图以及之后的曲线一致。

<table>
<tr><th width="50%">设置正确</th><th width="50%">漏选 COUNT 和 CRC-16</th></tr>
<tr><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/check_en_dark.webp">
  <img src="docs/img/check_en_light.webp" width="100%" alt="数据源窗口：以字节和数值显示收到的 COBS 帧">
</picture></td><td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/wrong_en_dark.webp">
  <img src="docs/img/wrong_en_light.webp" width="100%" alt="数据源窗口提示帧中含有 COUNT 和 CRC-16">
</picture></td></tr>
</table>

出错的帧会注明错误原因。更改数据类型或勾选项后，同一批帧会立即重新解析。

### 用 Python 读取

```python
from core.recording import open_recording

rec = open_recording('2026-12-29_11-32-59.fgd')      # 其余文件会自动找到
t, y = rec.read(100, 110, ['Mains U', 'Load I'])     # 第 100 秒到第 110 秒
print(rec.span(), [c.name for c in rec.channels])    # 起止时间和通道名称
```

需要源代码和 `numpy`，不需要 Qt。`read` 会把整个区间读入内存，因此一整天的数据请分段读取。在 MATLAB 和 SciPy 中使用
导出的 `.mat` 更方便。

### 工作原理

```mermaid
flowchart LR
  A["串口、Wi-Fi、信号发生器"] --> B["接收"] --> C["写入，每秒一次"] --> D[(".fgd：采样点和金字塔")]
  D --> E["读取和绘制"] --> F["窗口"]
  D --> G["测量、频谱、导出"]
```

接收、写入、绘制和计算各自在独立线程中运行：耗时的计算不会影响波形显示和数据接收。无论是记录过程中还是停止之后，波形都以
同样的方式从文件中读取。

```mermaid
flowchart LR
  A["采样点"] --> B["每 64 点的最小值、最大值、平均值和标准差"] --> C["每 512 点"] --> D["每 4096 点，依此类推"]
  D -.-> E(["屏幕选取合适的一级"])
  E ~~~ X["xxxxxxxxxxxx"]
  style X fill:none,stroke:none,color:transparent
```

文件中除了采样点还保存了金字塔，每一级比下一级粗 8 倍。屏幕根据缩放比例选取合适的一级，因此绘制一整天与绘制一秒所需的时间
相同，短暂的尖峰在任何缩放比例下都可见。

`.fgd` 文件就是普通的 SQLite 数据库。采样点无损压缩，每通道以 8192 点为一块。

### 实测数据

| 测试 | 结果 |
|:--|:--|
| 24 小时，6 通道，每通道 2850 点/秒，加速写入 | 2.46 亿行，419 MB，无丢失 |
| 显示其中任意时段 | 不超过 0.02 秒 |
| 对全部 24 小时进行测量 | 0.03 秒 |
| 实时连续记录 90 分钟，10 kHz × 6 通道 | 5410 万行，无中断 |
| 记录过程中强制结束程序 | 记录已修复 |
| 由 600 个文件组成的记录 | 0.5 秒内打开 |

文件大小取决于信号：噪声的压缩率较低。串口接收通过虚拟串口测试过，尚未在 Windows 上用真实线缆测试。如发现问题，
请提交 [Issue](https://github.com/mamkincoderr/FlowerGraph/issues)。

### 构建

```bat
git clone https://github.com/mamkincoderr/FlowerGraph.git
cd FlowerGraph
setup_venv.bat
.venv\Scripts\python.exe main.py                               :: 从源代码运行
.venv\Scripts\python.exe -m unittest discover -s tests         :: 测试
install\build.bat                                              :: 在 dist 中生成文件夹和 zip
```

`#datalogger` `#oscilloscope` `#signal-recorder` `#uart` `#serial-plotter` `#cobs` `#udp` `#ch32` `#stm32` `#esp32` `#fft` `#thd` `#time-series` `#sqlite` `#numpy` `#pyside6` `#matlab` `#数据记录仪` `#示波器`
