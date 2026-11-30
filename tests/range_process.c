/* Native regression, from the repository root using Bash and GCC:
 *   dsp=vendor/CMSIS-DSP
 *   tf=$dsp/Source/TransformFunctions
 *   tables=$dsp/Source/CommonTables
 *   gcc -O2 -std=c11 -D__GNUC_PYTHON__ -DDISABLEFLOAT16 -Iinclude \
 *     -I$dsp/Include -I$dsp/PrivateInclude tests/range_process.c \
 *     src/app/range_process.c $tables/arm_{common_tables,const_structs}.c \
 *     $tf/arm_{rfft_fast_init_f32,rfft_fast_f32,cfft_f32,cfft_init_f32}.c \
 *     $tf/arm_{cfft_radix8_f32,bitreversal2}.c -lm -o build/test_range_process
 *   build/test_range_process
 *
 * Compare every bin against an independent double-precision DFT of the
 * actual quantized ADC codes. */
#include "app/range_process.h"

#include <assert.h>
#include <math.h>
#include <string.h>

#define TAU 6.2831853071795864769

static range_process_config_t gate = {.near_m = 1.0f, .far_m = 10.0f};
static range_process_result_t result;
static range_background_t empty;
static int16_t codes[RANGE_FFT_SAMPLES];

static void synthesize(double bin, double amplitude, double second_amplitude) {
  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i) {
    double phase = TAU * i / RANGE_FFT_SAMPLES;
    codes[i] = (int16_t)lround(800.0 + amplitude * cos(phase * bin + 0.43) +
                               second_amplitude * cos(phase * 11.0));
  }
}

static void transform(void) {
  assert(range_process(codes, RANGE_FFT_SAMPLES, 400000, 767708, 800000, &gate,
                       &result));
}

static void no_return(void) {
  assert(!result.valid && result.peak_hz == 0.0f && result.distance_m == 0.0f &&
         result.peak_bin == 0 && result.peak_dbfs == RANGE_SPECTRUM_FLOOR_DBFS);
}

static void check_all_bins(void) {
  double mean = 0.0, coherent_sum = 0.0;
  double windowed[RANGE_FFT_SAMPLES];
  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i)
    mean += codes[i] / (double)RANGE_FFT_SAMPLES;
  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i) {
    double hann = 0.5 - 0.5 * cos(TAU * i / (RANGE_FFT_SAMPLES - 1U));
    coherent_sum += hann;
    windowed[i] = (codes[i] - mean) * hann;
  }
  for (unsigned k = 0; k < RANGE_FFT_BINS; ++k) {
    double re = 0.0, im = 0.0;
    for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i) {
      double phase = TAU * k * i / RANGE_FFT_SAMPLES;
      re += windowed[i] * cos(phase);
      im -= windowed[i] * sin(phase);
    }
    double one_sided = (k == 0 || k == RANGE_FFT_BINS - 1) ? 1.0 : 2.0;
    double amplitude = one_sided * hypot(re, im) / (coherent_sum * 32768.0);
    double measured = pow(10.0, result.spectrum_dbfs[k] / 20.0);
    assert(fabs(amplitude - measured) < 1e-6);
  }
}

int main(void) {
  synthesize(8.37, 8000.0, 0.0);
  int16_t original[RANGE_FFT_SAMPLES];
  memcpy(original, codes, sizeof(codes));
  transform();
  assert(memcmp(original, codes, sizeof(codes)) == 0);
  check_all_bins();
  assert(result.valid && result.peak_bin == 8);
  assert(fabs(result.peak_hz / 3125.0 - 8.37) < 0.02);
  double metres = 299792458.0 * result.peak_hz / (2.0 * 767708.0 * 800000.0);
  assert(fabs(result.distance_m - metres) < 1e-5);
  gate.far_m = 5.0f;
  transform();
  no_return();
  gate.far_m = 10.0f;
  synthesize(8.0, 10.0, 0.0);
  transform();
  no_return();
  synthesize(8.0, 0.0, 0.0);
  transform();
  no_return();
  for (unsigned k = 0; k < RANGE_FFT_BINS; ++k)
    assert(result.spectrum_dbfs[k] == RANGE_SPECTRUM_FLOOR_DBFS);

  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i)
    codes[i] = i % 2 ? -16384 : 16384;
  gate.far_m = 60.0f;
  transform();
  check_all_bins();
  no_return();
  gate.far_m = 10.0f;

  range_background_reset(&empty);
  gate.background = &empty;
  synthesize(4.0, 4000.0, 0.0);
  for (unsigned frame = 0; frame < RANGE_BACKGROUND_CHIRPS; ++frame) {
    transform();
    no_return();
    range_background_observe(&empty, &result);
  }
  transform();
  no_return();
  synthesize(4.0, 4000.0, 2000.0);
  transform();
  assert(result.valid && result.peak_bin == 11);
  float old_floor = empty.mean_dbfs[11];
  range_background_observe(&empty, &result);
  assert(empty.count == RANGE_BACKGROUND_CHIRPS &&
         empty.mean_dbfs[11] == old_floor);
  range_background_reset(&empty);
  assert(empty.count == 0);
  transform();
  no_return();

  assert(!range_process(codes, 61, 400000, 767708, 800000, &gate, &result));
  assert(!range_process(codes, RANGE_FFT_SAMPLES, 400000, 0, 800000, &gate,
                        &result));
  gate.near_m = NAN;
  assert(!range_process(codes, RANGE_FFT_SAMPLES, 400000, 767708, 800000, &gate,
                        &result));
  return 0;
}
