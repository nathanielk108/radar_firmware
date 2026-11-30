/* Host regression for the ADF4158 serial words and waveform lifecycle.
 * From the repository root:
 * cube=vendor/STM32CubeH7/Drivers
 * cc -std=c11 -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections \
 *   -DSTM32H743xx -Iinclude -isystem $cube/CMSIS/Include \
 *   -isystem $cube/CMSIS/Device/ST/STM32H7xx/Include \
 *   -isystem $cube/STM32H7xx_HAL_Driver/Inc -Wno-pointer-to-int-cast \
 *   -Wno-int-to-pointer-cast tests/pll_cw.c src/board/board_freq.c \
 *   -o /tmp/pll_cw && /tmp/pll_cw
 */
#include <assert.h>
#include <stdbool.h>
#include "board/board_pins.h"
#include "stm32h7xx_ll_gpio.h"

/* Decode the actual bit-banged data, rising clock, and latch-enable edges. */
static uint32_t register_word[8], step_bank[2], deviation_bank[2], shift;
static unsigned bits, writes;
static bool counter_reset_seen;
static bool data, connected, acquiring, warm_chirp;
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
    if ((shift & 7U) == 5U)
      deviation_bank[(shift >> 23) & 1U] = shift;
    if ((shift & 7U) == 6U)
      step_bank[(shift >> 23) & 1U] = shift;
    if ((shift & 15U) == 11U)
      counter_reset_seen = true;
    ++writes;
    bits = 0;
  }
}
#define LL_GPIO_SetOutputPin(p, n) gpio_level(p, n, true)
#define LL_GPIO_ResetOutputPin(p, n) gpio_level(p, n, false)
#include "../src/drivers/adf4158.c"
#include "../src/services/waveform.c"
#include "../src/system/firmware.c"

static bool timer_started, timer_fault, fail_saw_start;
static uint32_t timer_period, timer_steps, timer_delay;
static unsigned errors;
bool board_timer_symbols_start(uint32_t bits, uint8_t count, uint16_t period) {
  assert(!timer_started && bits == 0x2d && count == 8 && period == 100);
  timer_started = true;
  return true;
}
bool board_timer_symbols_error(void) { return timer_fault; }
bool board_timer_saw_start(uint32_t period, uint32_t steps, uint32_t delay) {
  assert(!timer_started);
  timer_period = period;
  timer_steps = steps;
  timer_delay = delay;
  timer_started = true;
  return !fail_saw_start; /* Exercise cleanup after partial arming. */
}
bool board_timer_saw_has_error(void) { return timer_fault; }
bool board_timer_txdata_stop(void) {
  timer_started = false;
  return true;
}
void log_write(log_level_t level, const char *format, ...) {
  (void)format;
  errors += level == LOG_LEVEL_ERROR;
}
bool usb_console_connected(void) { return connected; }
bool acquisition_active(void) { return acquiring; }
bool chirp_pll_owned(void) { return warm_chirp; }
acquisition_status_t acquisition_init(void) { return ACQUISITION_OK; }
acquisition_status_t acquisition_deinit(void) { return ACQUISITION_OK; }
const spi_config_t adc_master_spi_config = {0}, adc_slave_spi_config = {0};
spi_status_t spi_init(const spi_config_t *config) {
  (void)config;
  return SPI_STATUS_OK;
}
ad4683_status_t ad4683_init(void) { return AD4683_OK; }
const char *ad4683_status_name(ad4683_status_t status) {
  (void)status;
  return "test";
}
void board_gain_init(void) {}
void board_gain_disable(void) {}
void board_rf_power_on(void) {}
void board_rf_power_off(void) {}
bool board_power_5v_enabled(void) { return radar_ready; }
bool board_power_15v_enabled(void) { return radar_ready; }
void motion_poll(void) {}
void debug_swo_poll(void) {}
bool usb_init(void) { return true; }
void usb_task(bool vbus_present) { (void)vbus_present; }
bool usb_charge_connector_present(void) { return false; }
void usb_charge_task(void) {}
void storage_poll(void) {}
void time_delay_us(uint32_t us) { (void)us; }
uint32_t time_ms(void) { return now; }
bool time_expired(uint32_t start, uint32_t dur) { return now - start >= dur; }

static void check_pll_limits(void) {
  adf4158_fixed_config_t fixed = board_adf4158_ramp.pll;
  fixed.frequency_hz = 5800000000ULL;
  uint32_t shift_hz;
  unsigned before = writes;
  assert(adf4158_validate_fixed(&fixed) == ADF4158_STATUS_OK);
  assert(adf4158_validate_keying(&fixed, 78125, &shift_hz) ==
         ADF4158_STATUS_OK);
  assert(shift_hz == 78125 && writes == before);
  fixed.frequency_hz = fixed.min_frequency_hz;
  assert(adf4158_validate_keying(&fixed, 78125, NULL) ==
         ADF4158_STATUS_PLL_RANGE);
  assert(writes == before);
  fixed.frequency_hz = 5800000000ULL;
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
  ramp.pll.min_frequency_hz = ramp.pll.max_frequency_hz = 0;
  ramp.pll.frequency_hz = 2000000000ULL;
  ramp.pll.r_counter = 10U; /* 1 MHz PFD. */
  ramp.steps = 1024U;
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
  ramp.steps = 120U;
  ramp.chirp_us = 360U;
  ramp.bandwidth_hz = 50000000U;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(result.bandwidth_hz == 50000000U && result.chirp_ns == 360000U);
  assert(register_word[3] & (1U << 15)); /* Align INT and FRAC updates. */

  ramp = board_adf4158_ramp;
  ramp.external_step_hz = 0;
  ramp.steps = 100;
  ramp.chirp_us = 40986; /* Ideal divider 4098.6. 4099 is prime. */
  previous_writes = writes;
  assert(adf4158_validate_ramp(&ramp, &result) == ADF4158_STATUS_OK);
  assert((uint32_t)result.clk1 * result.clk2 == 4098 &&
         writes == previous_writes);
  ramp.steps = 0x100000;
  assert(adf4158_validate_ramp(&ramp, NULL) != ADF4158_STATUS_OK);
  ramp.steps = 0xfffff;
  ramp.chirp_us = ramp.steps;
  assert(adf4158_validate_ramp(&ramp, &result) == ADF4158_STATUS_OK);
  assert(writes == previous_writes);
}

/* Decode the programmed frequency increment in units of fPFD / 2^25. */
static int64_t deviation_units(unsigned bank) {
  uint32_t word = deviation_bank[bank];
  int16_t mantissa = (int16_t)((word >> 3) & 0xFFFFU);
  return (int64_t)mantissa * (1U << ((word >> 19) & 15U));
}

static void check_native_waveforms(void) {
  adf4158_ramp_config_t ramp = board_adf4158_ramp;
  ramp.pll.frequency_hz = 5800000000ULL;
  ramp.external_step_hz = 0;
  ramp.chirp_us = 320;
  ramp.steps = 32;
  ramp.bandwidth_hz = 5000000;
  adf4158_ramp_result_t result;
  for (unsigned mode = 0; mode <= ADF4158_RAMP_SINGLE; ++mode) {
    ramp.mode = (adf4158_ramp_mode_t)mode;
    assert(adf4158_program_ramp(&ramp, &result));
    assert(((register_word[3] >> 10) & 3U) == mode);
    assert((register_word[0] >> 31) == 0 && (deviation_bank[0] >> 29) == 0);
    assert(((step_bank[0] >> 3) & 0xFFFFFU) == 32);
    assert(deviation_units(0) == 524288 && result.chirp_ns == 320000);
  }
  ramp.descending = true;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(deviation_units(0) == -524288);
  ramp.descending = false;
  ramp.mode = ADF4158_RAMP_TRIANGLE;
  ramp.second_steps = 16;
  ramp.second_bandwidth_hz = 5000000;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(deviation_bank[1] & (1U << 24));
  assert(((step_bank[1] >> 3) & 0xFFFFFU) == 16);
  assert(deviation_units(1) == 1048576);
  ramp.second_steps = 0;
  ramp.second_bandwidth_hz = 0;
  ramp.mode = ADF4158_RAMP_SAWTOOTH;
  ramp.fsk_hz = 78125;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(deviation_bank[1] & (1U << 25));
  assert(deviation_units(1) == 262144);
  assert(result.step_ns == 5000 && result.chirp_ns == 320000);
  ramp.fsk_hz = -78125;
  assert(adf4158_program_ramp(&ramp, &result));
  assert(deviation_units(1) == -262144 && result.fsk_hz == -78125);
  ramp.pll.frequency_hz = board_adf4158_ramp.pll.min_frequency_hz;
  unsigned boundary_writes = writes;
  assert(!adf4158_program_ramp(&ramp, &result) && writes == boundary_writes);
  ramp.pll.frequency_hz = 5800000000ULL;
  ramp.fsk_hz = 0;
  ramp.parabolic = true;
  unsigned before = writes;
  assert(!adf4158_program_ramp(&ramp, &result) && before == writes);
  ramp.chirp_us = 70;
  ramp.steps = 7;
  ramp.mode = ADF4158_RAMP_TRIANGLE;
  ramp.bandwidth_hz = 5625000; /* (7+1)(7+2)/2 increments. */
  counter_reset_seen = false;
  assert(adf4158_program_ramp(&ramp, &result));
  adf4158_start_ramp();
  assert(deviation_units(0) == 524288 && (deviation_bank[0] & (1U << 28)));
  assert(counter_reset_seen && !(register_word[3] & (1U << 3)));
  ramp.mode = ADF4158_RAMP_SINGLE;
  ramp.bandwidth_hz = 4375000; /* 7(7+1)/2 increments. */
  assert(adf4158_program_ramp(&ramp, &result));
  assert(deviation_units(0) == 524288);
  adf4158_power_down();
}

int main(void) {
  waveform_config_t cw = {.mode = WAVEFORM_CW,
                          .start_hz = FIRMWARE_WAVEFORM_CW_HZ};
  waveform_config_t saved;
  waveform_result_t actual;
  assert(!firmware_waveform_status(NULL, NULL));
  radar_ready = true;
  assert(firmware_waveform_start() && writes == 0);
  radar_ready = false;
  assert(!firmware_waveform_configure(&cw, &actual));
  assert(!firmware_waveform_active() && writes == 0);
  assert(actual.min_hz == cw.start_hz && actual.max_hz == cw.start_hz);
  assert(firmware_waveform_start()); /* RF unavailable. */
  radar_ready = true;
  acquiring = true;
  assert(!firmware_waveform_configure(&cw, NULL));
  assert(firmware_waveform_start());
  acquiring = false;
  assert(firmware_capture_reserve() && !firmware_capture_reserve());
  assert(firmware_waveform_start());
  firmware_capture_release();
  warm_chirp = true;
  assert(firmware_waveform_start() && writes == 0);
  warm_chirp = false;
  now = UINT32_MAX - 5000U;
  assert(!firmware_waveform_start() && firmware_waveform_active());
  assert(firmware_waveform_start());
  waveform_config_t other = {.mode = WAVEFORM_CW, .start_hz = 5750000000ULL};
  assert(firmware_waveform_configure(&other, NULL));
  assert(writes == 10);
  assert(register_word[0] == (6UL << 27 | 580UL << 15));
  assert(register_word[2] == 0x0F40800AU); /* 10 MHz PFD, 5 mA, 8/9. */
  assert(register_word[3] == 0x43U);      /* Positive polarity, powered up. */
  connected = true;
  now += 3600000U;
  firmware_poll();
  assert(firmware_waveform_active() && writes == 10);
  connected = false;
  firmware_poll();
  assert(firmware_waveform_active() && writes == 10);
  firmware_waveform_stop();
  assert(!firmware_waveform_active() && radar_ready &&
         register_word[3] == 0x23U);
  unsigned stopped_writes = writes;
  firmware_waveform_stop();
  other.start_hz = 1;
  assert(firmware_waveform_configure(&other, NULL));
  assert(firmware_waveform_status(&saved, &actual) && writes == stopped_writes);
  assert(saved.start_hz == cw.start_hz && actual.min_hz == cw.start_hz);
  assert(!firmware_waveform_start() && writes == stopped_writes + 10);
  assert(register_word[0] == (6UL << 27 | 580UL << 15));
  firmware_waveform_stop();

  waveform_config_t keyed = {.mode = WAVEFORM_FSK,
                             .start_hz = 5800000000ULL,
                             .fsk_hz = 78125,
                             .symbol_count = 8,
                             .symbol_bits = 0x2d,
                             .symbol_us = 100};
  assert(!firmware_waveform_configure(&keyed, &actual));
  assert(actual.min_hz == keyed.start_hz - keyed.fsk_hz);
  assert(actual.max_hz == keyed.start_hz + keyed.fsk_hz);
  assert(!firmware_waveform_start());
  assert(firmware_waveform_configure(&cw, NULL)); /* Settling owns the PLL. */
  assert((register_word[3] & (3U << 8)) == (1U << 8));
  assert(deviation_units(0) == 262144);
  now += 19;
  firmware_poll();
  assert(!timer_started);
  ++now;
  firmware_poll();
  assert(timer_started);
  now += 20000;
  firmware_poll();
  assert(timer_started && firmware_waveform_active());
  timer_fault = true;
  firmware_poll();
  assert(!firmware_waveform_active() && !timer_started && errors == 1);
  timer_fault = false;
  assert(firmware_waveform_status(&saved, NULL) && saved.mode == WAVEFORM_FSK);
  assert(!firmware_waveform_start());
  now += BOARD_PLL_SETTLE_MS;
  firmware_poll();
  assert(timer_started);
  assert(firmware_rf_enable(false));
  assert(!timer_started && !firmware_waveform_active() && !radar_ready);
  assert(firmware_waveform_status(&saved, NULL) && saved.mode == WAVEFORM_FSK);
  assert(firmware_waveform_start());
  assert(firmware_rf_enable(true) && !firmware_waveform_active());
  assert(!firmware_waveform_start());
  firmware_waveform_stop();
  keyed.mode = WAVEFORM_PSK;
  keyed.fsk_hz = 0;
  assert(!firmware_waveform_configure(&keyed, NULL));
  assert(!firmware_waveform_start());
  assert((register_word[3] & (3U << 8)) == (1U << 9));
  /* A stop during settling must cancel the pending symbol timer. */
  firmware_waveform_stop();
  now += BOARD_PLL_SETTLE_MS;
  firmware_poll();
  assert(!timer_started && !firmware_waveform_active());

  waveform_config_t single = {.mode = WAVEFORM_SINGLE,
                              .start_hz = cw.start_hz,
                              .span_hz = 5000000,
                              .steps = 32,
                              .duration_us = 320};
  assert(!firmware_waveform_configure(&single, NULL));
  for (unsigned repeat = 0; repeat < 2; ++repeat) {
    assert(!firmware_waveform_start());
    assert(!(register_word[0] & (1UL << 31)));
    now += BOARD_PLL_SETTLE_MS;
    firmware_poll();
    assert(register_word[0] & (1UL << 31));
    firmware_waveform_stop();
    assert(!firmware_waveform_active() && register_word[3] == 0x23U);
  }

  waveform_config_t saw = single;
  saw.mode = WAVEFORM_SAW;
  saw.steps = 120;
  saw.duration_us = 240;
  for (unsigned i = 0; i < 2U; ++i) {
    saw.delay_us = i ? 50U : 0U;
    assert(!firmware_waveform_configure(&saw, NULL));
    assert(!firmware_waveform_start());
    now += BOARD_PLL_SETTLE_MS;
    firmware_poll();
    assert(timer_started && timer_period == 480U && timer_steps == 120U);
    assert(timer_delay == 240U * saw.delay_us);
    assert(!(register_word[7] & (1UL << 17))); /* MCU times the base dwell. */
    assert(register_word[5] & (1UL << 29));
    assert(((register_word[3] >> 10) & 3U) == ADF4158_RAMP_SAWTOOTH);
    unsigned running_writes = writes;
    now += 100;
    firmware_poll();
    assert(firmware_waveform_active() && writes == running_writes);
    firmware_waveform_stop();
    assert(!timer_started && !(register_word[0] & (1UL << 31)) &&
           register_word[3] == 0x23U);
  }

  assert(!firmware_waveform_start());
  now += BOARD_PLL_SETTLE_MS;
  firmware_poll();
  assert(timer_started);
  timer_fault = true;
  unsigned previous_errors = errors;
  firmware_poll();
  assert(!timer_started && !firmware_waveform_active());
  assert(register_word[3] == 0x23U && errors == previous_errors + 1U);
  timer_fault = false;
  assert(!firmware_waveform_start());
  fail_saw_start = true;
  now += BOARD_PLL_SETTLE_MS;
  firmware_poll();
  assert(!timer_started && !firmware_waveform_active());
  assert(register_word[3] == 0x23U && errors == previous_errors + 2U);
  fail_saw_start = false;

  adf4158_ramp_result_t profile;
  adf4158_ramp_config_t capture = board_adf4158_ramp;
  capture.pll.max_frequency_hz = BOARD_RADAR_TX_MAX_HZ;
  assert(adf4158_program_ramp(&capture, &profile));
  adf4158_start_ramp();
  assert((register_word[0] >> 27) == 16U); /* Ramp on, MUXOUT high-Z. */
  assert(register_word[5] & (1U << 29));
  assert(((step_bank[0] >> 3) & 0xFFFFFU) == 254U);
  assert(deviation_units(0) == (20125 << 7));
  assert(profile.step_hz == 767708U && profile.bandwidth_hz == 194997787U);
  assert(profile.min_frequency_hz == 5705000000ULL &&
         profile.max_frequency_hz == 5899997787ULL);
  assert(profile.step_ns == 1250U && profile.chirp_ns == 317500U);
  ++capture.bandwidth_hz;
  assert(adf4158_validate_ramp(&capture, NULL) == ADF4158_STATUS_PLL_RANGE);
  check_pll_limits();
  check_native_waveforms();
  return 0;
}
