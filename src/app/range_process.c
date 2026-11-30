#include "app/range_process.h"

#include "dsp/transform_functions.h"
#include <math.h>
#include <string.h>

#define NYQUIST_BIN (RANGE_FFT_BINS - 1U)
#define SPEED_OF_LIGHT_M_S 299792458.0f
#define MIN_PEAK_DBFS (-50.0f)
#define CALIBRATED_MIN_DBFS (-55.0f)
#define EMPTY_MARGIN_DB 12.0f
/* Require 10 dB above the nearby bins outside the Hann main lobe. */
#define LOCAL_POWER_RATIO 10.0f

static arm_rfft_fast_instance_f32 fft;
static float window[RANGE_FFT_SAMPLES];
static float samples_f32[RANGE_FFT_SAMPLES], packed_fft[RANGE_FFT_SAMPLES];

static bool init_fft(void) {
  if (fft.fftLenRFFT == RANGE_FFT_SAMPLES)
    return true;
  if (arm_rfft_fast_init_128_f32(&fft) != ARM_MATH_SUCCESS)
    return false;

  /* Symmetric Hann has sum (N-1)/2. Normalize to full-scale ADC codes here
   * so that the FFT only needs one-sided scaling for the interior bins. */
  const float period = (float)(RANGE_FFT_SAMPLES - 1U);
  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i)
    window[i] =
        (1.0f - cosf(6.28318530718f * (float)i / period)) / (period * 32768.0f);
  return true;
}

void range_background_reset(range_background_t *background) {
  if (background)
    memset(background, 0, sizeof(*background));
}

void range_background_observe(range_background_t *background,
                              const range_process_result_t *result) {
  if (!background || !result || background->count >= RANGE_BACKGROUND_CHIRPS)
    return;
  float weight = 1.0f / (float)++background->count;
  for (unsigned k = 0; k < RANGE_FFT_BINS; ++k)
    background->mean_dbfs[k] +=
        (result->spectrum_dbfs[k] - background->mean_dbfs[k]) * weight;
}

static float local_power(const float *power, int k) {
  /* Leave one guard bin on either side of the peak. DC and Nyquist are
   * unpaired, so use only interior bins to estimate the background. */
  static const int offset[] = {-3, -2, 2, 3};
  float sum = 0.0f;
  unsigned count = 0;
  for (unsigned i = 0; i < sizeof(offset) / sizeof(offset[0]); ++i) {
    int neighbor = k + offset[i];
    if (neighbor > 0 && neighbor < (int)NYQUIST_BIN) {
      sum += power[neighbor];
      ++count;
    }
  }
  return sum / (float)count;
}

bool range_process(const int16_t *samples, uint16_t count,
                   uint32_t sample_rate_hz, uint32_t step_hz,
                   uint32_t step_rate_hz, const range_process_config_t *config,
                   range_process_result_t *result) {
  if (!samples || count != RANGE_FFT_SAMPLES || !sample_rate_hz || !step_hz ||
      !step_rate_hz || !config || !result || !isfinite(config->near_m) ||
      !isfinite(config->far_m) || config->near_m < 0.0f ||
      config->far_m <= config->near_m || !init_fft())
    return false;

  int32_t sum = 0;
  for (unsigned i = 0; i < count; ++i)
    sum += samples[i];
  float mean = (float)sum / (float)count;
  for (unsigned i = 0; i < count; ++i)
    samples_f32[i] = ((float)samples[i] - mean) * window[i];
  arm_rfft_fast_f32(&fft, samples_f32, packed_fft, 0U);

  /* CMSIS packs DC and Nyquist into the first two floats. The time-domain
   * scratch is free after the transform. */
  float *power = samples_f32;
  power[0] = packed_fft[0] * packed_fft[0];
  power[NYQUIST_BIN] = packed_fft[1] * packed_fft[1];
  for (unsigned k = 1; k < NYQUIST_BIN; ++k) {
    float re = packed_fft[2U * k], im = packed_fft[2U * k + 1U];
    power[k] = 4.0f * (re * re + im * im);
  }
  for (unsigned k = 0; k < RANGE_FFT_BINS; ++k)
    result->spectrum_dbfs[k] = power[k] > 1.0e-16f ? 10.0f * log10f(power[k])
                                                   : RANGE_SPECTRUM_FLOOR_DBFS;

  result->valid = false;
  result->peak_bin = 0;
  result->distance_m = 0.0f;
  result->peak_hz = 0.0f;
  result->peak_dbfs = RANGE_SPECTRUM_FLOOR_DBFS;
  if (config->background && config->background->count < RANGE_BACKGROUND_CHIRPS)
    return true;

  float bin_hz = (float)sample_rate_hz / (float)count;
  float slope = (float)step_hz * (float)step_rate_hz;
  float metres_per_hz = SPEED_OF_LIGHT_M_S / (2.0f * slope);
  for (unsigned k = 1; k < NYQUIST_BIN; ++k) {
    float center = result->spectrum_dbfs[k];
    float minimum =
        config->background
            ? fmaxf(CALIBRATED_MIN_DBFS,
                    config->background->mean_dbfs[k] + EMPTY_MARGIN_DB)
            : MIN_PEAK_DBFS;
    if (center < minimum || power[k] <= power[k - 1U] ||
        power[k] < power[k + 1U] ||
        power[k] < LOCAL_POWER_RATIO * local_power(power, (int)k))
      continue;
    /* A Nyquist tone puts part of its Hann main lobe in bin N/2-1. */
    if (k == NYQUIST_BIN - 1U && power[k] <= 4.0f * power[NYQUIST_BIN])
      continue;

    float offset = 0.0f;
    float peak_level = center;
    if (k > 1U && k < NYQUIST_BIN - 1U) {
      float left = result->spectrum_dbfs[k - 1U];
      float right = result->spectrum_dbfs[k + 1U];
      float curvature = left - 2.0f * center + right;
      if (curvature < 0.0f && left > RANGE_SPECTRUM_FLOOR_DBFS &&
          right > RANGE_SPECTRUM_FLOOR_DBFS) {
        offset = 0.5f * (left - right) / curvature;
        peak_level -= 0.25f * (left - right) * offset;
      }
    }
    float frequency = ((float)k + offset) * bin_hz;
    float distance = frequency * metres_per_hz;
    if (distance < config->near_m || distance > config->far_m ||
        peak_level <= result->peak_dbfs)
      continue;
    result->valid = true;
    result->peak_bin = (uint16_t)k;
    result->peak_hz = frequency;
    result->distance_m = distance;
    result->peak_dbfs = peak_level;
  }
  return true;
}
