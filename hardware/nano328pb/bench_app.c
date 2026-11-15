/* GPL-3.0. Local Nano/Guard24 hardware-bench application.
 * ATmega328PB, 16 MHz, UART 250000 8N1, automatic RS-485 direction.
 * Only LED PD5 is driven; PD2 is not configured or written.
 * The watchdog remains enabled. No unsolicited UART output.
 */
#include <avr/io.h>
#include <avr/wdt.h>
#include <stdint.h>

#if !defined(__AVR_ATmega328PB__)
#error This bench application requires the physically identified ATmega328PB
#endif
#if F_CPU != 16000000UL
#error This bench application requires 16 MHz
#endif

volatile uint8_t boot_reset_flags __attribute__((section(".noinit")));
volatile uint8_t application_mcusr __attribute__((section(".noinit")));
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
    for (uint8_t i = 0; i < 4; ++i) {
        out[i] = (uint8_t)value;
        value >>= 8;
    }
}

static void reply(uint8_t command)
{
    uint8_t packet[17] = {'N', '3', '2', '8', 1, command,
                         boot_reset_flags, application_mcusr};
    put_u32_le(packet + 8, ++request_counter);
    put_u32_le(packet + 12, uptime_ms);
    packet[16] = 0;
    for (uint8_t i = 0; i < 16; ++i)
        packet[16] = crc8(packet[16], packet[i]);

    /* Flush RX and suppress transceiver self-echo while transmitting. */
    UCSR0B = _BV(TXEN0);
    UCSR0A = _BV(TXC0); /* U2X0=0, clear the old transmit-complete flag. */
    for (uint8_t i = 0; i < sizeof(packet); ++i) {
        while (!(UCSR0A & _BV(UDRE0))) {}
        UDR0 = packet[i];
    }
    while (!(UCSR0A & _BV(TXC0))) {}
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
}

int main(void)
{
    /* Startup disabled interrupts and set the watchdog to about one second. */
    PORTD &= (uint8_t)~_BV(PD5);
    DDRD |= _BV(PD5);
    PORTD |= _BV(PD0); /* Idle pull-up for the UART receiver. */
    UCSR0B = 0;
    UCSR0A = _BV(TXC0);
    UBRR0H = 0;
    UBRR0L = 3;
    UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);

    /* Poll a 1 ms timer; no interrupts or timer output pins are enabled. */
    TCCR0A = _BV(WGM01);
    TCCR0B = _BV(CS01) | _BV(CS00);
    OCR0A = 249;
    TCNT0 = 0;
    TIFR0 = _BV(OCF0A);
    uint16_t led_ms = 0;

    for (;;) {
        wdt_reset();
        if (TIFR0 & _BV(OCF0A)) {
            TIFR0 = _BV(OCF0A);
            ++uptime_ms;
            if (++led_ms == 500) {
                PORTD ^= _BV(PD5);
                led_ms = 0;
            }
        }
        if (UCSR0A & _BV(RXC0)) {
            uint8_t status = UCSR0A;
            uint8_t command = UDR0;
            if (status & (_BV(FE0) | _BV(DOR0) | _BV(UPE0))) continue;
            if (command == 0x70 || command == 0x73 || command == 0x62) {
                reply(command);
                if (command == 0x62) mat_boot_request();
            }
        }
    }
}
