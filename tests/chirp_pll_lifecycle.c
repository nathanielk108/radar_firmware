/* Host regression for PLL ownership in single captures and multi-capture runs.
 * From the repository root:
 * cube=vendor/STM32CubeH7/Drivers
 * cc -std=c11 -O2 -DSTM32H743xx -Iinclude -isystem "$cube/CMSIS/Include" \
 *   -isystem "$cube/CMSIS/Device/ST/STM32H7xx/Include" \
 *   tests/chirp_pll_lifecycle.c -o /tmp/chirp_pll_lifecycle
 * /tmp/chirp_pll_lifecycle
 */
#include <assert.h>
#include "stm32h7xx.h"

/* Replace only CPU interrupt instructions. The capture state machine is real. */
#define __get_PRIMASK() 0U
#define __disable_irq() ((void)0)
#define __set_PRIMASK(state) ((void)(state))
#include "../src/services/chirp.c"

const adf4158_ramp_config_t board_adf4158_ramp = {
    .pll.frequency_hz = 5725000000ULL,
    .external_step_hz = 800000U,
    .steps = 120U,
};
static uint32_t now_ms;
static unsigned programs, ramp_starts, ramp_stops, power_downs, timer_starts;
static bool pll_powered, adc_armed, timer_error, cw_active;

bool firmware_pll_cw_active(void) { return cw_active; }

uint32_t time_ms(void) { return now_ms; }
uint32_t time_us(void) { return now_ms * 1000U; }
bool time_expired(uint32_t start_ms, uint32_t duration_ms) {
  return now_ms - start_ms >= duration_ms;
}

bool adf4158_program_ramp(const adf4158_ramp_config_t *config,
                          adf4158_ramp_result_t *result) {
  assert(!pll_powered && config->steps == 120U);
  ++programs;
  pll_powered = true;
  result->bandwidth_hz = 150000000U;
  result->step_hz = 1250000U;
  return true;
}
void adf4158_start_ramp(void) { assert(pll_powered); ++ramp_starts; }
void adf4158_stop_ramp(void) { assert(pll_powered); ++ramp_stops; }
void adf4158_power_down(void) { pll_powered = false; ++power_downs; }

bool board_timer_chirp_prepare(const board_chirp_timing_t *timing) {
  return timing->step_count == board_adf4158_ramp.steps;
}
void board_timer_chirp_start(void) { assert(pll_powered); ++timer_starts; }
bool board_timer_chirp_complete(void) { return true; }
bool board_timer_chirp_has_error(void) { return timer_error; }
bool board_timer_chirp_stop(void) { return true; }
uint16_t board_gain_get_mv(void) { return 2500U; }

bool acquisition_active(void) { return adc_armed; }
acquisition_status_t acquisition_burst_arm(uint16_t samples) {
  assert(!adc_armed && samples == 61U);
  adc_armed = true;
  return ACQUISITION_OK;
}
acquisition_status_t acquisition_burst_train_arm(uint16_t samples, uint16_t count,
                                                uint16_t *stride) {
  assert(count == 64U);
  *stride = 64U;
  return acquisition_burst_arm(samples);
}
acquisition_status_t acquisition_burst_stop(void) {
  adc_armed = false;
  return ACQUISITION_OK;
}
acquisition_status_t acquisition_burst_finish(acquisition_block_t *block) {
  assert(adc_armed);
  block->count = 61U;
  return acquisition_burst_stop();
}

int main(void) {
  chirp_capture_t result;
  cw_active = true;
  assert(chirp_capture_run_next(64, 781) == ACQUISITION_BUSY);
  assert(chirp_capture_train_start(64, 781) == ACQUISITION_BUSY);
  assert(chirp_capture_start() == ACQUISITION_BUSY);
  assert(!adc_armed && !chirp_pll_owned() && programs == 0);
  cw_active = false;
  assert(chirp_capture_run_next(64, 781) == ACQUISITION_OK);
  chirp_capture_release_run();
  assert(pll_powered && adc_armed && chirp_pll_owned());
  now_ms = 19;
  assert(chirp_capture_poll(&result) == ACQUISITION_BUSY && timer_starts == 0);
  now_ms = 20;
  assert(chirp_capture_poll(&result) == ACQUISITION_BUSY && timer_starts == 1);
  assert(chirp_capture_poll(&result) == ACQUISITION_OK);
  assert(pll_powered && programs == 1 && ramp_stops == 1 && power_downs == 0);
  assert(!chirp_capture_active() && chirp_pll_owned());
  assert(chirp_capture_start() == ACQUISITION_BUSY);

  /* The saved-to-disk interval has already covered the base-frequency dwell. */
  now_ms += 100;
  assert(chirp_capture_run_next(64, 781) == ACQUISITION_OK);
  assert(chirp_capture_poll(&result) == ACQUISITION_BUSY && timer_starts == 2);
  assert(chirp_capture_poll(&result) == ACQUISITION_OK);
  assert(programs == 1 && ramp_starts == 2 && ramp_stops == 2);
  assert(result.samples.count == 61 && result.step_hz == 1250000U);
  chirp_capture_release_run();
  chirp_capture_release_run();
  assert(!pll_powered && !chirp_pll_owned() && power_downs == 1);

  assert(chirp_capture_run_next(64, 781) == ACQUISITION_OK);
  assert(chirp_capture_cancel() == ACQUISITION_OK);
  chirp_capture_release_run();
  assert(!pll_powered && !adc_armed && power_downs == 2);

  assert(chirp_capture_run_next(64, 781) == ACQUISITION_OK);
  now_ms += 20;
  assert(chirp_capture_poll(&result) == ACQUISITION_BUSY);
  timer_error = true;
  assert(chirp_capture_poll(&result) == ACQUISITION_DMA_ERROR);
  assert(!pll_powered && !adc_armed && power_downs == 3);
  timer_error = false;

  assert(chirp_capture_start() == ACQUISITION_OK);
  now_ms += 20;
  assert(chirp_capture_poll(&result) == ACQUISITION_BUSY);
  assert(chirp_capture_poll(&result) == ACQUISITION_OK);
  assert(!pll_powered && power_downs == 4 && programs == 4);
  return 0;
}
