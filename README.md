# MAT Bootloader — Guard24 r2

256-байтный загрузчик для MAT на ATmega8L и ATmega16/16L/16A. Guard24 r2 обновляет приложение по полудуплексной RS‑485, находит устройства по 24-битному ID и позволяет опознать выбранную плату по LED. Тактовая частота платы 7,3728 МГц, типовая скорость загрузчика 115200 бод. [Особенности порта ATmega16](docs/atmega16.md)

| Компонент | Назначение |
|---|---|
| Guard24 r2: [ATmega8](boottool/firmware/guard24_hold.S), [ATmega16](boottool/firmware/guard24_hold_m16.S) | Полные исходники AVR. Каждая boot-секция занимает 256 байт. В ATmega16 — 250 байт кода с LED и 6 свободных байт. |
| [BootTool 0.2.0](boottool) | Windows GUI и CLI для персонализации и первичной установки через ISP. Выбор MCU, генерация образа, автоматическое назначение ID, установка Flash, EEPROM, fuse и lock bits и проверка результата. |
| [App Flasher 0.2.0](app-flasher) | Windows GUI и CLI для обновления приложения через RS‑485 с CNTR440. Выбор MCU, поиск, мигание выбранного узла, резервная копия, запись и проверка. |
| [Протокол](docs/protocol.md) | Форматы кадров, обнаружение, вход, команды, удержание сеанса и обработка ошибок. |

Готовые Windows x64 программы и лицензии доступны в [Releases](../../releases). Исходники содержат ассемблерные шаблоны, генератор и модели загрузчика, обе утилиты и соответствующие исходники встроенного AVRDUDE 8.1-mat-sck2 и libusb.

## Установка и обновление

1. Подключите ISP-программатор. В BootTool выберите MCU или загрузите профиль [ATmega8L PD5](boottool/examples/mat-pd5.json), [ATmega16](boottool/examples/mat-atmega16.json), [ATmega16L](boottool/examples/mat-atmega16l.json) либо [ATmega16A](boottool/examples/mat-atmega16a.json). Проверьте частоту, питание, DE/RE и полярность LED. `Program` выполняет заводскую установку с заменой всей Flash и EEPROM. BootTool сохраняет предварительную копию. ID автоматически назначается непосредственно перед записью из текущего 20-секундного интервала UTC. [Правила назначения ID](boottool/docs/identity-policy.txt)
2. Для дальнейшего обновления подключите CNTR440 с поддержкой SEND_BREAK (прошивка v39 или новее). В App Flasher выберите MCU и скорость загрузчика, нажмите «Найти платы». При работающем приложении дождитесь окна удержания BREAK, затем перезапустите питание платы или подайте RESET и нажмите OK.
3. Выберите найденный ID и HEX/BIN приложения, собранного для этой модели MCU. «Прошить и проверить» записывает изменившиеся страницы приложения и сверяет образ. Его предел — 7936 байт для ATmega8L и 16128 байт для ATmega16. «Проверить» сравнивает приложение с выбранным файлом. Окно сохраняет сеанс после обеих операций, выбранная плата мигает при включённом LED в профиле. «Запустить приложение» освобождает соединение и даёт watchdog завершить сеанс. Эта кнопка действует на всю обслуживаемую группу, поскольку BREAK общий для сегмента.

Тестовый образ `*_TEST_123456` нужен для сверки байтов и экспериментов на изолированной плате. Для установки используйте BootTool с профилем своей платы. Команда `generate-test --config FILE --id HEX6 --output PREFIX` экспортирует образ с заданным тестовым ID без доступа к оборудованию и без резервирования ID.

## Сборка

В BootTool комплект `deps/` содержит закреплённый backend, а `backend/` — исходники, патчи и рецепт его сборки. Сборка Windows x64 использует MinGW-w64 GCC, Windres и Objdump. Если инструменты называются `gcc.exe`, `windres.exe`, `objdump.exe`, передайте эти имена параметрами.

```powershell
cd boottool
./tools/build_windows.ps1 -Compiler gcc -Windres windres -Objdump objdump
python tools/verify_gnu_firmware.py --avr-bin C:/path/to/avr-gcc/bin
python tools/verify_gnu_m16.py --avr-bin C:/path/to/avr-gcc/bin
```

Две команды проверки отдельно собирают исходники GNU AVR и сверяют варианты ATmega8 и ATmega16 с генератором шаблонов. Для App Flasher нужны Python с Tk, MinGW-w64 GCC и зависимости из `requirements.txt`. Сборка выполняет тесты перед упаковкой EXE.

```powershell
cd app-flasher
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./tools/build_windows.ps1 -Compiler gcc -Python ./.venv/Scripts/python.exe
```

Обе сборки размещают EXE в `build/windows/` своего компонента. Для версии 0.2.0 выполнены независимые GNU-сборки, проверки генератора, Windows CLI и форм, модели исполнения AVR и 42 теста App Flasher. [Результаты проверки 0.2.0](docs/release-0.2.0.md). Полный цикл записи и чтения приложения ранее проверен на ATmega8L. Аппаратных испытаний нового порта ATmega16 пока нет.

Код MAT и производный код urboot распространяются по GPLv3. У зависимостей сохранены собственные лицензии и уведомления. [GPLv3](LICENSE) · [Лицензии BootTool](boottool/licenses) · [Лицензии App Flasher](app-flasher/licenses)
