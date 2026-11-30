#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum {
  ADF4158_STATUS_OK = 0,
  ADF4158_STATUS_INVALID_CONFIG,
  ADF4158_STATUS_PLL_RANGE,
  ADF4158_STATUS_RAMP_TIMING,
  ADF4158_STATUS_DEVIATION,
  ADF4158_STATUS_RAMP_DELAY
} adf4158_status_t;

adf4158_status_t adf4158_last_status(void);
const char *adf4158_status_name(adf4158_status_t status);

typedef struct {
  uint32_t reference_hz;
  uint64_t frequency_hz;
  uint8_t r_counter;
  uint8_t cp_current;
  bool reference_doubler;
  bool reference_div2;
  bool prescaler_8_9;
  bool positive_pd;
  uint64_t
      min_frequency_hz; // Optional board RF limits. Zero uses the IC limit.
  uint64_t max_frequency_hz;
} adf4158_fixed_config_t;

typedef enum {
  ADF4158_RAMP_SAWTOOTH = 0,
  ADF4158_RAMP_TRIANGLE = 1,
  ADF4158_RAMP_SINGLE_SAWTOOTH = 2,
  ADF4158_RAMP_SINGLE = 3
} adf4158_ramp_mode_t;

typedef struct {
  adf4158_fixed_config_t pll;
  uint32_t bandwidth_hz;
  uint32_t chirp_us; // Duration for internally clocked ramps.
  uint32_t delay_us; // 0 disables inter-ramp delay.
  uint32_t steps;
  adf4158_ramp_mode_t mode;
  uint32_t external_step_hz; // 0 uses the internal ramp clock.
  bool descending;
  bool parabolic; // Single burst or triangle. Bandwidth is the total excursion.
  uint32_t second_steps; // Alternate two triangles with a common step clock.
  uint32_t second_bandwidth_hz;
  int32_t fsk_hz; // Signed shift superimposed by the internal clock.
  /* For a repeating saw, quantize chirp_us and delay_us using the PLL dividers.
   * TXDATA supplies those step clocks and the dwell at the base frequency. */
  bool saw_timed_by_txdata;
} adf4158_ramp_config_t;

typedef struct {
  uint32_t step_hz;
  uint32_t bandwidth_hz;
  uint64_t step_ns;  // One clock interval (one FSK substep).
  uint64_t chirp_ns; // Duration of the first bank's programmed steps.
  uint64_t delay_ns;
  uint64_t interval_ns; // First excursion plus delay, excluding return/reset.
  uint32_t second_bandwidth_hz;
  int32_t fsk_hz;
  uint64_t min_frequency_hz;
  uint64_t max_frequency_hz;
  int16_t deviation;
  uint8_t deviation_offset;
  uint16_t clk1;
  uint16_t clk2;
} adf4158_ramp_result_t;

void adf4158_power_down(void);

/* Validation performs no bus writes and leaves the active profile intact. */
adf4158_status_t adf4158_validate_fixed(const adf4158_fixed_config_t *config);
/* TXDATA switches between +/- shift from the carrier, or 0/180 degrees
   when fsk_hz is zero. actual_fsk_hz is optional. */
adf4158_status_t adf4158_validate_keying(const adf4158_fixed_config_t *config,
                                         uint32_t fsk_hz,
                                         uint32_t *actual_fsk_hz);
bool adf4158_program_keying(const adf4158_fixed_config_t *config,
                            uint32_t fsk_hz, uint32_t *actual_fsk_hz);
adf4158_status_t adf4158_validate_ramp(const adf4158_ramp_config_t *config,
                                       adf4158_ramp_result_t *result);
bool adf4158_program_fixed(const adf4158_fixed_config_t *config);
/* Load the ramp registers with ramp enable clear. Keep TXDATA low while
   programming or arming an externally clocked ramp. */
bool adf4158_program_ramp(const adf4158_ramp_config_t *config,
                          adf4158_ramp_result_t *result);

void adf4158_stop_ramp(void);
void adf4158_start_ramp(void);
