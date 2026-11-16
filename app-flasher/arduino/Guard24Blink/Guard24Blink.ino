/* Guard24 0.7 exits with WDT disabled. This example deliberately enables WDT;
 * it is an application policy, not a mandatory bootloader startup workaround.
 * Select the exact target MCU in the Arduino core.
 * LED is PD5 / Arduino D5 on the Nano stand. Never feed WDT from an ISR here. */
#include <avr/io.h>
#include <avr/wdt.h>

void guard24_watchdog_start(void) __attribute__((naked, used, section(".init3")));
void guard24_watchdog_start(void)
{
    MCUSR = 0;
    wdt_enable(WDTO_1S);
    /* .init3 falls through to the next CRT startup section; no return. */
}

void setup()
{
    pinMode(5, OUTPUT);
}

void loop()
{
    wdt_reset();
    digitalWrite(5, HIGH);
    delay(250);
    wdt_reset();
    digitalWrite(5, LOW);
    delay(250);
}
