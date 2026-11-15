# MAT Bootloader — Guard24

Загрузчик для MAT на ATmega8L, ATmega16/16L/16A и ATmega88/168/328, включая P-варианты. Код занимает не более 256 байт; аппаратная boot-секция ATmega328 — 512 байт. Guard24 обновляет приложение по полудуплексной RS‑485, находит устройства по 24-битному ID и позволяет опознать выбранную плату по LED. Тактовая частота платы 7,3728 МГц, типовая скорость загрузчика 115200 бод. [ATmega16](docs/atmega16.md) · [ATmega88/168/328 и размещение кода](docs/atmega88-168-328.md)

| Компонент | Назначение |
|---|---|
| Guard24: [ATmega8](boottool/firmware/guard24_hold.S), [ATmega16](boottool/firmware/guard24_hold_m16.S), [ATmega88/168/328](boottool/firmware/guard24_hold_modern.S) | Полные исходники AVR. Код с LED: 250 байт на ATmega8/16 и 256 байт на 88/168/328. |
| [BootTool 0.5.0](boottool) | Windows GUI и CLI для персонализации и первичной установки через ISP. Выбор MCU и режима DE/RE, генерация образа, автоматическое назначение ID, установка Flash, EEPROM, fuse и lock bits и проверка результата. |
| [App Flasher 0.5.0](app-flasher) | Windows GUI и CLI для обновления приложения через CNTR440 RS‑485 либо обычный COM-порт с BREAK. Выбор MCU, поиск, мигание выбранного узла, резервная копия, запись и проверка. |
| [Протокол](docs/protocol.md) | Форматы кадров, обнаружение, вход, команды, удержание сеанса и обработка ошибок. |

Готовые Windows x64 программы и лицензии доступны в [Releases](../../releases). Исходники содержат ассемблерные шаблоны, генератор и модели загрузчика, обе утилиты и соответствующие исходники встроенного AVRDUDE 8.1-mat-sck2 и libusb.

Начиная с 0.5.0 загрузчик ATmega328/328P с DE/RE и LED занимает **256 непрерывных байт `7E00..7EFF`**. Все функции сохранены; аппаратный резерв остаётся 512 байт. App Flasher поддерживает также установленные загрузчики прежней компоновки. [Изменения и проверка 0.5.0](docs/release-0.5.0.md).

## Установка и обновление

1. Подключите ISP-программатор. В BootTool выберите MCU или загрузите профиль [ATmega8L PD5](boottool/examples/mat-pd5.json), [ATmega16](boottool/examples/mat-atmega16.json), [ATmega16L](boottool/examples/mat-atmega16l.json) либо [ATmega16A](boottool/examples/mat-atmega16a.json). Проверьте частоту, питание, DE/RE и полярность LED. `Program` выполняет заводскую установку с заменой всей Flash и EEPROM. BootTool сохраняет предварительную копию. ID автоматически назначается непосредственно перед записью из текущего 20-секундного интервала UTC. [Правила назначения ID](boottool/docs/identity-policy.txt)
2. Для дальнейшего обновления подключите CNTR440 с поддержкой SEND_BREAK (прошивка v39 или новее) либо обычный COM-адаптер с BREAK. В App Flasher выберите транспорт, MCU и скорость загрузчика; для обычного COM также укажите порт. Нажмите «Найти платы». При работающем приложении дождитесь окна удержания BREAK, затем перезапустите питание платы или подайте RESET и нажмите OK. [Подключение RS-232 и профиль без DE/RE](docs/serial-rs232.md).
3. Выберите найденный ID и HEX/BIN приложения, собранного для этой модели MCU. «Прошить и проверить» записывает изменившиеся страницы приложения и сверяет образ. Его предел — 7936 байт для ATmega8L/88, 16128 байт для ATmega16/168 и 32256 байт для ATmega328. «Проверить» сравнивает приложение с выбранным файлом. Окно сохраняет сеанс после обеих операций, выбранная плата мигает при включённом LED в профиле. «Запустить приложение» освобождает соединение и даёт watchdog завершить сеанс. Эта кнопка действует на всю обслуживаемую группу, поскольку BREAK общий для сегмента.

Тестовый образ `*_TEST_123456` нужен для сверки байтов и экспериментов на изолированной плате. Для установки используйте BootTool с профилем своей платы. Команда `generate-test --config FILE --id HEX6 --output PREFIX` экспортирует образ с заданным тестовым ID без доступа к оборудованию и без резервирования ID.

## Сборка

В BootTool комплект `deps/` содержит закреплённый backend, а `backend/` — исходники, патчи и рецепт его сборки. Сборка Windows x64 использует MinGW-w64 GCC, Windres и Objdump. Если инструменты называются `gcc.exe`, `windres.exe`, `objdump.exe`, передайте эти имена параметрами.

```powershell
cd boottool
./tools/build_windows.ps1 -Compiler gcc -Windres windres -Objdump objdump
python tools/verify_windows.py --compiler gcc --model --avr-bin C:/path/to/avr-gcc/bin
python tools/verify_gnu_firmware.py --avr-bin C:/path/to/avr-gcc/bin
python tools/verify_gnu_m16.py --avr-bin C:/path/to/avr-gcc/bin
python tools/verify_gnu_modern.py --avr-bin C:/path/to/avr-gcc/bin
python tools/verify_gnu_no_de.py --avr-bin C:/path/to/avr-gcc/bin
```

Команды проверки отдельно собирают исходники GNU AVR и сверяют варианты всех семейств с генератором шаблонов. Для App Flasher нужны Python с Tk, MinGW-w64 GCC и зависимости из `requirements.txt`. Сборка выполняет тесты перед упаковкой EXE.

```powershell
cd app-flasher
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./tools/build_windows.ps1 -Compiler gcc -Python ./.venv/Scripts/python.exe
```

Обе сборки размещают EXE в `build/windows/` своего компонента. [Результаты проверки 0.2.0](docs/release-0.2.0.md) · [0.3.0](docs/release-0.3.0.md) · [0.4.0](docs/release-0.4.0.md) · [0.5.0](docs/release-0.5.0.md). Полный цикл записи и чтения приложения через CNTR440 ранее проверен на ATmega8L. Аппаратных испытаний новых портов ATmega16/88/168/328 и обычного COM-транспорта пока нет.

Код MAT и производный код urboot распространяются по GPLv3. У зависимостей сохранены собственные лицензии и уведомления. [GPLv3](LICENSE) · [Лицензии BootTool](boottool/licenses) · [Лицензии App Flasher](app-flasher/licenses)
