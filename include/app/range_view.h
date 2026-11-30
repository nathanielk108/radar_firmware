#pragma once

#include <stdbool.h>

/* Foreground only. Start before arming a burst and update between bursts. */
const char *range_view_start(float near_m, float far_m);
void range_view_update(bool valid, float distance_m);
void range_view_stop(void);
