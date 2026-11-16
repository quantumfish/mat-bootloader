/* GPL-3.0. ATmega328PB watchdog-handoff hardware fixture, 16 MHz, 250000 8N1.
 * Default build NEVER configures or feeds WDT during startup or normal work.
 * Only explicit 'b' calls the production mailbox/WDT-reset helper.
 * SERVICE_WDT=1 builds a separate positive-control application.
 */
#include <avr/io.h>
#include <avr/wdt.h>
#include <stdint.h>
#if !defined(__AVR_ATmega328PB__) || F_CPU != 16000000UL
#error ATmega328PB at 16 MHz required
#endif
#ifndef SERVICE_WDT
#define SERVICE_WDT 0
#endif
volatile uint8_t boot_reset_flags __attribute__((section(".noinit")));
volatile uint8_t application_mcusr __attribute__((section(".noinit")));
volatile uint8_t startup_wdtcsr __attribute__((section(".noinit")));
extern void mat_boot_request(void) __attribute__((noreturn));
static uint32_t request_counter;
static uint32_t uptime_ms;

static uint8_t crc8(uint8_t crc, uint8_t value)
{
    crc ^= value;
    for (uint8_t bit = 0; bit < 8; ++bit)
        crc = (uint8_t)((crc << 1) ^ ((crc & 0x80) ? 0x07 : 0));
    return crc;
}
static void put_u32_le(uint8_t *out, uint32_t value)
{
    for (uint8_t i = 0; i < 4; ++i) { out[i] = (uint8_t)value; value >>= 8; }
}
static void reply(uint8_t command)
{
    uint8_t packet[20] = {'W','3','2','8',1,command,boot_reset_flags,
                         application_mcusr,startup_wdtcsr,WDTCSR,SERVICE_WDT};
    put_u32_le(packet + 11, ++request_counter);
    put_u32_le(packet + 15, uptime_ms);
    packet[19] = 0;
    for (uint8_t i = 0; i < 19; ++i) packet[19] = crc8(packet[19],packet[i]);
    UCSR0B = _BV(TXEN0);
    UCSR0A = _BV(TXC0);
    for (uint8_t i = 0; i < sizeof(packet); ++i) {
        while (!(UCSR0A & _BV(UDRE0))) {}
        UDR0 = packet[i];
    }
    while (!(UCSR0A & _BV(TXC0))) {}
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
}
int main(void)
{
#if SERVICE_WDT
    MCUSR = 0;
    wdt_enable(WDTO_1S);
#endif
    PORTD &= (uint8_t)~_BV(PD5);
    DDRD |= _BV(PD5);
    PORTD |= _BV(PD0);
    UCSR0B = 0;
    UCSR0A = _BV(TXC0);
    UBRR0H = 0;
    UBRR0L = 3;
    UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
    TCCR0A = _BV(WGM01);
    TCCR0B = _BV(CS01) | _BV(CS00);
    OCR0A = 249;
    TCNT0 = 0;
    TIFR0 = _BV(OCF0A);
    uint16_t led_ms = 0;
    for (;;) {
#if SERVICE_WDT
        wdt_reset();
#endif
        if (TIFR0 & _BV(OCF0A)) {
            TIFR0 = _BV(OCF0A);
            ++uptime_ms;
            if (++led_ms == 500) { PORTD ^= _BV(PD5); led_ms = 0; }
        }
        if (UCSR0A & _BV(RXC0)) {
            uint8_t status = UCSR0A;
            uint8_t command = UDR0;
            if (status & (_BV(FE0) | _BV(DOR0) | _BV(UPE0))) continue;
            if (command == 'p' || command == 's' || command == 'b') {
                reply(command);
                if (command == 'b') mat_boot_request();
            }
        }
    }
}
