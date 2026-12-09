#pragma once

#include <stdbool.h>
#include <stdint.h>

#define SCOPE_SWEEP_MAX_CHIRPS 64U
#define SCOPE_SWEEP_MIN_INTERVAL_US 500U
#define SCOPE_SWEEP_MAX_INTERVAL_US 1000000U

/* External IF acquisition. One marked RF sweep per interval, finite train.
 * Start returns NULL on acceptance. Poll from foreground before motion USB. */
const char *scope_sweep_start(uint32_t chirps, uint32_t interval_us);
bool scope_sweep_active(void);
void scope_sweep_poll(void);
void scope_sweep_stop(void);
