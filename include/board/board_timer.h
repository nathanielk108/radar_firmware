#pragma once

#include <stdbool.h>
#include <stdint.h>

#define BOARD_CHIRP_MAX_STEPS 256U
#define BOARD_CHIRP_MAX_COUNT 64U

typedef struct {
  uint32_t adc_start_ticks;
  uint32_t first_step_ticks;
  uint32_t step_period_ticks;
  uint32_t step_high_ticks;
  uint32_t end_ticks;
  uint32_t reset_ticks;
  uint16_t step_count;
  uint16_t chirp_count;
} board_chirp_timing_t;

void board_timer_adc_init(void);

/* TIM2 and TIM16 both run at 240 MHz. Arm TIM16 in one-pulse mode first;
 * TIM2 CH4 starts TIM16 through DMA. CH2 marks the last sweep step on J1-6.
 * A train repeats the pulse pattern every end_ticks and adds one TXDATA
 * reset pulse at reset_ticks. CH3 sets one-pulse mode in the last interval.
 */
bool board_timer_chirp_prepare(const board_chirp_timing_t *timing);
/* External scope mode leaves TIM16 and ADC acquisition untouched. CH2
 * requests a DMA read of the 1 MHz TIM5 clock on each J1-6 marker rise.
 * Its timestamp includes DMA bus latency. Valid until the timer is reused. */
bool board_timer_scope_prepare(const board_chirp_timing_t *timing);
uint16_t board_timer_scope_marker_count(void);
uint32_t board_timer_scope_marker_us(uint16_t index);
void board_timer_chirp_start(void);
bool board_timer_chirp_complete(void);
bool board_timer_chirp_has_error(void);

/* Repeating sawtooth with one reset step and an optional dwell at base.
 * Both durations are in APB timer ticks. */
bool board_timer_saw_start(uint32_t step_ticks, uint32_t steps,
                           uint32_t delay_ticks);
bool board_timer_saw_has_error(void);

/* Repeat count right-aligned symbols on TXDATA, most significant first.
 * The first timer update ends an initial low interval and starts symbol one. */
bool board_timer_symbols_start(uint32_t bits, uint8_t count,
                               uint16_t symbol_us);
bool board_timer_symbols_error(void);

/* Disarm either TIM2 output and hold TXDATA low before reusing the DMA streams.
 */
bool board_timer_txdata_stop(void);
