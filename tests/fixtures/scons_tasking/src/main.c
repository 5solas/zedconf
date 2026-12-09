#include <string.h>
#include "board.h"
#include "drv/timer.h"
#ifndef __TASKING__
#error "not tasking"
#endif
int main(void) { char s[8]; memset(s, 0, sizeof s); board_init(); return (int)timer_now(); }
