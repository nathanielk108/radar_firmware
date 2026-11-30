#pragma once

#include "drivers/adf4158.h"

#define BOARD_PLL_SETTLE_MS 20U
/* Upper edge of the QPA9501 transmit amplifier's rated band. */
#define BOARD_RADAR_TX_MAX_HZ 5900000000ULL

extern const adf4158_ramp_config_t board_adf4158_ramp;

void board_freq_init(void);
void board_freq_hold_txdata_low(void);
/* TIM2_CH1 must be driving the inactive level before selecting its AF. */
void board_freq_use_txdata_timer(void);

/* J1-6 is idle low. Establish TIM2_CH2's inactive level before selecting AF1.
 * Explicit SWO logging builds reserve this contact for trace instead. */
void board_freq_scope_trigger_low(void);
void board_freq_scope_trigger_timer(void);
