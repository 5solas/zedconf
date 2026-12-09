#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
typedef struct {
    volatile __sfrbit32 unsigned int EN  : 1;
    volatile __sfrbit32 unsigned int CNT : 31;
} TIMER_CTRL_bits;
#define TIMER0 (*(volatile TIMER_CTRL_bits *)0xF0000100u)
extern __far uint32_t g_ticks;
bool board_init(void);
