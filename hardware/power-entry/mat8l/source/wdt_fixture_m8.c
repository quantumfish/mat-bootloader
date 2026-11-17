/* GPL-3.0. Isolated ATmega8L MAT observer: no watchdog operations in normal
 * execution. UART38400, DE PD2, LED PD5; b/c are explicit reset requests. */
#include <avr/io.h>
#include <stdint.h>
#if !defined(__AVR_ATmega8__) || F_CPU != 7372800UL
#error ATmega8 at 7372800 Hz required
#endif
volatile uint8_t boot_reset_flags __attribute__((section(".noinit")));
volatile uint8_t application_mcusr __attribute__((section(".noinit")));
volatile uint8_t startup_wdtcsr __attribute__((section(".noinit")));
volatile uint8_t startup_spl __attribute__((section(".noinit")));
volatile uint8_t startup_sph __attribute__((section(".noinit")));
extern void mat_boot_request(void) __attribute__((noreturn));
extern void mat_cold_reset(void) __attribute__((noreturn));
static uint32_t request_counter, uptime_ms;

static uint8_t crc8(uint8_t crc, uint8_t value)
{
    crc ^= value;
    for (uint8_t bit=0; bit<8; ++bit)
        crc=(uint8_t)((crc<<1)^((crc&0x80)?7:0));
    return crc;
}
static void put_u32_le(uint8_t *out, uint32_t value)
{
    for (uint8_t i=0;i<4;++i) { out[i]=(uint8_t)value; value>>=8; }
}
static void transmit(uint8_t *packet,uint8_t size)
{
    packet[size-1]=0;
    for (uint8_t i=0;i<size-1;++i) packet[size-1]=crc8(packet[size-1],packet[i]);
    UCSRB=_BV(TXEN);                 /* flush receive FIFO and suppress echo */
    PORTD|=_BV(PD2);                 /* enable RS-485 transmitter */
    UCSRA=_BV(TXC);
    for (uint8_t i=0;i<size;++i) {
        while (!(UCSRA&_BV(UDRE))) {}
        UDR=packet[i];
    }
    while (!(UCSRA&_BV(TXC))) {}      /* release only after final stop bit */
    PORTD&=(uint8_t)~_BV(PD2);
    UCSRB=_BV(RXEN)|_BV(TXEN);
}
static void reply(uint8_t command)
{
    uint8_t packet[20]={'W','3','2','8',1,command,boot_reset_flags,
        application_mcusr,startup_wdtcsr,WDTCR,0};
    put_u32_le(packet+11,++request_counter);
    put_u32_le(packet+15,uptime_ms);
    transmit(packet,sizeof(packet));
}
static void clock_reply(void)
{
    /* Classic8 has no CLKPR or XFDCSR. UCSRC shares UBRRH and its special
     * timed-read sequence is deliberately omitted. FF denotes unavailable. */
    uint8_t packet[33]={'W','C','L','K',3,'f',boot_reset_flags,application_mcusr,
        startup_wdtcsr,WDTCR,0xff,0xff,0xff,0xff,startup_spl,startup_sph,
        MCUCSR,OSCCAL,UBRRL,UBRRH,UCSRA,UCSRB,0xff,0};
    put_u32_le(packet+24,++request_counter);
    put_u32_le(packet+28,uptime_ms);
    transmit(packet,sizeof(packet));
}
int main(void)
{
    PORTD&=(uint8_t)~(_BV(PD2)|_BV(PD5));
    DDRD|=_BV(PD2)|_BV(PD5);
    PORTD|=_BV(PD0);
    UCSRB=0;
    UCSRA=_BV(TXC);
    UBRRH=0;
    UBRRL=11;
    UCSRC=_BV(URSEL)|_BV(UCSZ1)|_BV(UCSZ0);
    UCSRB=_BV(RXEN)|_BV(TXEN);
    TCCR1A=0;
    TCCR1B=_BV(WGM12)|_BV(CS10);
    OCR1A=7372;                      /* 7373 clocks ~= 1.000027 ms */
    TCNT1=0;
    TIFR=_BV(OCF1A);
    uint16_t led_ms=0;
    for (;;) {
        if (TIFR&_BV(OCF1A)) {
            TIFR=_BV(OCF1A);
            ++uptime_ms;
            if (++led_ms==500) { PORTD^=_BV(PD5);led_ms=0; }
        }
        if (UCSRA&_BV(RXC)) {
            uint8_t status=UCSRA,command=UDR;
            if (status&(_BV(FE)|_BV(DOR)|_BV(PE))) continue;
            if (command=='f') { clock_reply();continue; }
            if (command=='p'||command=='s'||command=='b'||command=='c') {
                reply(command);
                if (command=='b') mat_boot_request();
                if (command=='c') mat_cold_reset();
            }
        }
    }
}
