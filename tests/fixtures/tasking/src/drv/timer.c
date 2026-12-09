#include "board.h"
#include "drv/timer.h"
#pragma section fardata "cpu0_dlmu"
__far uint32_t g_ticks;
#pragma section fardata restore
static uint8_t buf[64] __align(8);
const uint32_t magic __at(0xA0001000) = 0x12345678u;
__fract gain = 0.5r;
void __interrupt(5) __vector_table(0) __enable_ timer_isr(void)
{
    g_ticks++;
    TIMER0.EN = 1;
    __putbit(1, (int *)&g_ticks, 3);
    __nop();
}
void __trap(1) __bisr_(4) trap1(void) { (void)__get_tin(); }
uint32_t timer_now(void)
{
    int st = __disable_and_save();
    uint32_t v = g_ticks;
    __restore(st);
    __isync();
    unsigned int core = (unsigned int)__mfcr(0xFE1C);
    __mtcr(0xFE2C, 0);
    unsigned int res;
    __asm("mul %0, %1, %2" : "=d"(res) : "d"(core), "d"(v));
    buf[0] = (uint8_t)__clz((int)res);
    return v + (uint32_t)__bitsizeof(int);
}
