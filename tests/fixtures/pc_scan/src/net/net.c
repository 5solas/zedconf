#include "net/net.h"
#include "space.h"
bool net_ok(void) { return space_value() > 0; }
