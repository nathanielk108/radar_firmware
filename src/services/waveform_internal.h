#pragma once

#include "services/waveform.h"

/* Configure validates in RAM. Start requires exclusive access to the PLL. */
const char *waveform_configure(const waveform_config_t *config,
                               waveform_result_t *result);
const char *waveform_start(void);
bool waveform_status(waveform_config_t *config, waveform_result_t *result);
const char *waveform_poll(void);
void waveform_stop(void);
