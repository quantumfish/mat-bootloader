/* GPL-3.0. MAT ATmega8L watchdog handoff observer.
 * Fixed stand: 7.3728 MHz, 115200 8N1, RS-485 DE+/RE PD2, LED PD5 high.
 * Default mode does not write/feed WDT during startup or ordinary operation.
 * Explicit command 'b' alone requests the loader using the production helper.
 */
#include <avr/io.h>
#include <avr/wdt.h>
#include <stdint.h>
#if !defined(__AVR_ATmega8__) || F_CPU != 7372800UL
#error MAT ATmega8L at 7.3728 MHz required
#endif
#ifndef SERVICE_WDT
#define SERVICE_WDT 0
#endif
#if SERVICE_WDT != 0 && SERVICE_WDT != 1
#error SERVICE_WDT must be zero or one
#endif
#if (F_CPU % 1600UL) || (F_CPU / 1600UL > 65536UL)
#error Five-millisecond Timer1 tick must be exact with prescaler eight
#endif
volatile uint8_t boot_reset_flags __attribute__((section(".noinit")));
volatile uint8_t application_mcucsr __attribute__((section(".noinit")));
volatile uint8_t startup_wdtcr __attribute__((section(".noinit")));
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
    uint8_t packet[20] = {'W','8','L','0',1,command,boot_reset_flags,
                         application_mcucsr,startup_wdtcr,WDTCR,SERVICE_WDT};
    put_u32_le(packet + 11, ++request_counter);
    put_u32_le(packet + 15, uptime_ms);
    packet[19] = 0;
    for (uint8_t i = 0; i < 19; ++i) packet[19] = crc8(packet[19],packet[i]);
    /* Disable RX before driving the shared line; restore it after TXC and DE. */
    UCSRB = _BV(TXEN);
    UCSRA = _BV(TXC);
    PORTD |= _BV(PD2);
    for (uint8_t i = 0; i < sizeof(packet); ++i) {
        while (!(UCSRA & _BV(UDRE))) {}
        UDR = packet[i];
    }
    while (!(UCSRA & _BV(TXC))) {}
    PORTD &= (uint8_t)~_BV(PD2);
    UCSRB = _BV(RXEN) | _BV(TXEN);
}
int main(void)
{
#if SERVICE_WDT
    MCUCSR = 0;
    wdt_enable(WDTO_1S);
#endif
    PORTD &= (uint8_t)~(_BV(PD2) | _BV(PD5));
    DDRD |= _BV(PD2) | _BV(PD5);
    PORTD |= _BV(PD0);
    UCSRB = 0;
    UCSRA = _BV(TXC);
    UBRRH = 0;
    UBRRL = (F_CPU / (16UL * 115200UL)) - 1;
    /* UCSRC shares its I/O address with UBRRH on classic ATmega8. */
    UCSRC = _BV(URSEL) | _BV(UCSZ1) | _BV(UCSZ0);
    UCSRB = _BV(RXEN) | _BV(TXEN);
    TCCR1A = 0;
    TCCR1B = 0;
    OCR1A = (F_CPU / 1600UL) - 1;
    TCNT1 = 0;
    TIFR = _BV(OCF1A);
    TCCR1B = _BV(WGM12) | _BV(CS11);
    uint16_t led_ms = 0;
    for (;;) {
#if SERVICE_WDT
        wdt_reset();
#endif
        if (TIFR & _BV(OCF1A)) {
            TIFR = _BV(OCF1A);
            uptime_ms += 5;
            led_ms += 5;
            if (led_ms >= 500) { PORTD ^= _BV(PD5); led_ms = 0; }
        }
        if (UCSRA & _BV(RXC)) {
            uint8_t status = UCSRA;
            uint8_t command = UDR;
            if (status & (_BV(FE) | _BV(DOR) | _BV(PE))) continue;
            if (command == 'p' || command == 's' || command == 'b') {
                reply(command);
                if (command == 'b') mat_boot_request();
            }
        }
    }
}
