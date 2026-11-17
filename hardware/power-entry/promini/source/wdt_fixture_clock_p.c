/* ISOLATED RESEARCH FIXTURE: c replies, invalidates mailbox, and WDT-resets. */
/* GPL-3.0. ATmega328P watchdog-handoff hardware fixture, 8 MHz, requested38400 actual38461.538 8N1 application; boot remains250000.
 * Default build NEVER configures or feeds WDT during startup or normal work.
 * Only explicit 'b' calls the production mailbox/WDT-reset helper.
 * SERVICE_WDT=1 builds a separate positive-control application.
 */
#include <avr/io.h>
#include <avr/wdt.h>
#include <stdint.h>
#if !defined(__AVR_ATmega328P__) || F_CPU != 8000000UL
#error ATmega328P at 8 MHz required
#endif
#ifndef SERVICE_WDT
#define SERVICE_WDT 0
#endif
volatile uint8_t boot_reset_flags __attribute__((section(".noinit")));
volatile uint8_t application_mcusr __attribute__((section(".noinit")));
volatile uint8_t startup_wdtcsr __attribute__((section(".noinit")));
extern void mat_boot_request(void) __attribute__((noreturn));
extern void mat_cold_reset(void) __attribute__((noreturn));
volatile uint8_t startup_clkpr __attribute__((section(".noinit")));
volatile uint8_t startup_spl __attribute__((section(".noinit")));
volatile uint8_t startup_sph __attribute__((section(".noinit")));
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
/* Reads only: no clock/prescaler/WDT changes in either observation path. */
static void transmit(uint8_t *packet, uint8_t size)
{
    packet[size - 1] = 0;
    for (uint8_t i = 0; i < size - 1; ++i)
        packet[size - 1] = crc8(packet[size - 1], packet[i]);
    UCSR0B = _BV(TXEN0);
    UCSR0A = _BV(TXC0);
    for (uint8_t i = 0; i < size; ++i) {
        while (!(UCSR0A & _BV(UDRE0))) {}
        UDR0 = packet[i];
    }
    while (!(UCSR0A & _BV(TXC0))) {}
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
}
static void reply(uint8_t command)
{
    uint8_t packet[20] = {'W','3','2','8',1,command,boot_reset_flags,
                         application_mcusr,startup_wdtcsr,WDTCSR,SERVICE_WDT};
    put_u32_le(packet + 11, ++request_counter);
    put_u32_le(packet + 15, uptime_ms);
    transmit(packet, sizeof(packet));
}
static void clock_reply(void)
{
    uint8_t packet[33] = {'W','C','L','K',2,'f',boot_reset_flags,application_mcusr,
        startup_wdtcsr,WDTCSR,startup_clkpr,CLKPR,0xff,0xff,
        startup_spl,startup_sph,MCUSR,OSCCAL,UBRR0L,UBRR0H,UCSR0A,UCSR0B,UCSR0C,SERVICE_WDT};
    put_u32_le(packet + 24, ++request_counter);
    put_u32_le(packet + 28, uptime_ms);
    transmit(packet, sizeof(packet));
}
int main(void)
{
#if SERVICE_WDT
    MCUSR = 0;
    wdt_enable(WDTO_1S);
#endif
    PORTB &= (uint8_t)~_BV(PB5);
    DDRB |= _BV(PB5);
    PORTD |= _BV(PD0);
    UCSR0B = 0;
    UCSR0A = _BV(TXC0);
    UBRR0H = 0;
    UBRR0L = 12;
    UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
    TCCR0A = _BV(WGM01);
    TCCR0B = _BV(CS01) | _BV(CS00);
    OCR0A = 124;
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
            if (++led_ms == 500) { PORTB ^= _BV(PB5); led_ms = 0; }
        }
        if (UCSR0A & _BV(RXC0)) {
            uint8_t status = UCSR0A;
            uint8_t command = UDR0;
            if (status & (_BV(FE0) | _BV(DOR0) | _BV(UPE0))) continue;
            if (command == 'f') { clock_reply(); continue; }
            if (command == 'p' || command == 's' || command == 'b' || command == 'c') {
                reply(command);
                if (command == 'b') mat_boot_request();
                if (command == 'c') mat_cold_reset();
            }
        }
    }
}
