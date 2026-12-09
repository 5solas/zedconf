#include <stdio.h>
#include "util/util.h"
#include "net/net.h"
#include "space.h"
int main(void) { printf("%d %d\n", util_add(1,2), net_ok()); return 0; }
