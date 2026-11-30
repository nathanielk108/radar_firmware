#pragma once

#include <stdbool.h>
#include <stdint.h>

#define RANGE_FFT_SAMPLES 128U
#define RANGE_FFT_BINS (RANGE_FFT_SAMPLES / 2U + 1U)
#define RANGE_SPECTRUM_FLOOR_DBFS (-160.0f)
#define RANGE_BACKGROUND_CHIRPS 32U

typedef struct {
  float mean_dbfs[RANGE_FFT_BINS];
  uint16_t count;
} range_background_t;

typedef struct {
  float near_m;
  float far_m;
  /* NULL for immediate detection. A partially filled profile suppresses
   * estimates during calibration. Reset when scene, RX, gain or sweep changes.
   */
  const range_background_t *background;
} range_process_config_t;

typedef struct {
  /* DC through Nyquist. One-sided peak amplitudes referenced to 32768 ADC
   * codes, corrected for the Hann window's coherent gain. */
  float spectrum_dbfs[RANGE_FFT_BINS];
  float peak_hz;
  float distance_m;
  float peak_dbfs;
  uint16_t peak_bin;
  bool valid;
} range_process_result_t;

void range_background_reset(range_background_t *background);
void range_background_observe(range_background_t *background,
                              const range_process_result_t *result);

/* Foreground only. Uses private scratch space. Returns false for bad input.
 * A successful transform always publishes its spectrum. When no in-gate
 * return qualifies, valid is false, peak_dbfs is the floor and bin/Hz/m are 0.
 */
bool range_process(const int16_t *samples, uint16_t count,
                   uint32_t sample_rate_hz, uint32_t step_hz,
                   uint32_t step_rate_hz, const range_process_config_t *config,
                   range_process_result_t *result);
