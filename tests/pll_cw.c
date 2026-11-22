/* Linux host regression for the ADF4158 serial words and bounded CW session.
 * From the repository root:
 * cube=vendor/STM32CubeH7/Drivers
 * cc -std=c11 -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections \
 *   -DSTM32H743xx -Iinclude -isystem $cube/CMSIS/Include \
 *   -isystem $cube/CMSIS/Device/ST/STM32H7xx/Include \
 *   -isystem $cube/STM32H7xx_HAL_Driver/Inc -Wno-pointer-to-int-cast \
 *   -Wno-int-to-pointer-cast tests/pll_cw.c src/board/board_freq.c -o /tmp/pll_cw
 * /tmp/pll_cw
 */
#include <assert.h>
#include <stdbool.h>
#include "board/board_pins.h"
#include "stm32h7xx_ll_gpio.h"

/* Decode the actual bit-banged data, rising clock, and latch-enable edges. */
static uint32_t register_word[8], shift;
static unsigned bits, writes;
static bool data, connected, acquiring, recording_run, warm_chirp;
static uint32_t now;

static void gpio_level(GPIO_TypeDef *port, uint32_t pins, bool high) {
  if (port == FREQ_DATA_PORT && pins == (1U << FREQ_DATA_PIN))
    data = high;
  if (high && port == FREQ_CLK_PORT && pins == (1U << FREQ_CLK_PIN)) {
    shift = (shift << 1) | data;
    ++bits;
  }
  if (high && port == FREQ_LE_PORT && pins == (1U << FREQ_LE_PIN)) {
    assert(bits == 32U);
    register_word[shift & 7U] = shift;
    ++writes;
    bits = 0;
  }
}
#define LL_GPIO_SetOutputPin(p, n) gpio_level(p, n, true)
#define LL_GPIO_ResetOutputPin(p, n) gpio_level(p, n, false)
#include "../src/drivers/adf4158.c"
#include "../src/system/firmware.c"

bool usb_console_connected(void) { return connected; }
bool acquisition_active(void) { return acquiring; }
bool chirp_pll_owned(void) { return warm_chirp; }
radar_run_status_t radar_run_status(void) {
  return (radar_run_status_t){
      .state = recording_run ? RADAR_RUN_RUNNING : RADAR_RUN_IDLE};
}
void motion_poll(void) {}
void debug_swo_poll(void) {}
void usb_task(void) {}
void usb_charge_task(void) {}
void storage_poll(void) {}
void time_delay_us(uint32_t us) { (void)us; }
uint32_t time_ms(void) { return now; }
bool time_expired(uint32_t start, uint32_t dur) { return now - start >= dur; }

static void check_pll_limits(void) {
  adf4158_fixed_config_t fixed = board_adf4158_fixed;
  fixed.r_counter = 10U;
  fixed.reference_hz = 260000000U;
  assert(adf4158_program_fixed(&fixed));
  unsigned previous_writes = writes;
  ++fixed.reference_hz;
  assert(!adf4158_program_fixed(&fixed) && writes == previous_writes);
  fixed.r_counter = 2U;
  fixed.reference_doubler = true;
  fixed.reference_hz = 16000000U;
  assert(adf4158_program_fixed(&fixed));
  previous_writes = writes;
  ++fixed.reference_hz;
  assert(!adf4158_program_fixed(&fixed) && writes == previous_writes);

  adf4158_ramp_result_t result;
  adf4158_ramp_config_t ramp = board_adf4158_ramp;
  ramp.pll.frequency_hz = 2000000000ULL;
  ramp.pll.r_counter = 10U; /* 1 MHz PFD. */
  ramp.steps = 256U;
  ramp.bandwidth_hz = 256000000U;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(result.bandwidth_hz == 256000000U);
  previous_writes = writes;
  ramp.bandwidth_hz = 257000000U;
  assert(!adf4158_program_ramp(&ramp, &result) && writes == previous_writes);
  ramp.pll.frequency_hz = 4000000000ULL;
  ramp.bandwidth_hz = 96000000U; /* Endpoint INT = 4096. */
  assert(!adf4158_program_ramp(&ramp, &result) && writes == previous_writes);

  ramp.pll.r_counter = 1U;
  ramp.pll.prescaler_8_9 = false;
  ramp.pll.frequency_hz = 2970000000ULL;
  ramp.steps = 101U; /* Rounding the nearest step would exceed 3 GHz. */
  ramp.bandwidth_hz = 30000000U;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(result.bandwidth_hz <= 30000000U && result.bandwidth_hz > 29999000U);
  previous_writes = writes;
  ++ramp.bandwidth_hz;
  assert(!adf4158_program_ramp(&ramp, &result) && writes == previous_writes);

  ramp = board_adf4158_ramp;
  ramp.pll.r_counter = 3U; /* PFD = 10,000,000/3 Hz. */
  ramp.external_step_hz = 0U;
  ramp.chirp_us = 360U;
  ramp.bandwidth_hz = 50000000U;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(result.bandwidth_hz == 50000000U && result.chirp_ns == 360000U);
  assert(register_word[3] & (1U << 15)); /* Align INT and FRAC updates. */
}

int main(void) {
  assert(!firmware_pll_cw_start());
  radar_ready = true;
  assert(!firmware_pll_cw_start());
  connected = acquiring = true;
  assert(!firmware_pll_cw_start());
  acquiring = false;
  recording_run = true;
  assert(!firmware_pll_cw_start());
  recording_run = false;
  warm_chirp = true;
  assert(!firmware_pll_cw_start());
  warm_chirp = false;
  now = UINT32_MAX - 5000U;
  assert(firmware_pll_cw_start() && firmware_pll_cw_active());
  assert(!firmware_pll_cw_start());
  assert(writes == 10);
  assert(register_word[0] == (6UL << 27 | 580UL << 15));
  assert(register_word[2] == 0x0F40800AU); /* 10 MHz PFD, 5 mA, 8/9. */
  assert(register_word[3] == 0x43U);      /* Positive polarity, powered up. */
  now += 9999U;
  firmware_poll();
  assert(firmware_pll_cw_active() && writes == 10);
  ++now;
  firmware_poll();
  assert(!firmware_pll_cw_active() && radar_ready && register_word[3] == 0x23U);
  assert(firmware_pll_cw_start());
  connected = false;
  firmware_poll();
  assert(!firmware_pll_cw_active() && radar_ready && register_word[3] == 0x23U);
  connected = true;
  assert(firmware_pll_cw_start());
  firmware_pll_cw_stop();
  assert(!firmware_pll_cw_active() && radar_ready && register_word[3] == 0x23U);

  adf4158_ramp_result_t profile;
  assert(adf4158_program_ramp(&board_adf4158_ramp, &profile));
  adf4158_start_ramp();
  assert((register_word[0] >> 27) == 16U); /* Ramp on, MUXOUT high-Z. */
  assert(register_word[5] & (1U << 29));
  assert(profile.step_hz == 1250000U && profile.bandwidth_hz == 150000000U);
  assert(profile.step_ns == 1250U && profile.chirp_ns == 150000U);
  check_pll_limits();
  return 0;
}
