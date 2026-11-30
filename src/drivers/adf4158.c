#include "drivers/adf4158.h"
#include "board/board_pins.h"
#include "platform/time.h"
#include "stm32h7xx_ll_gpio.h"

#define ADF4158_MODULUS (1ULL << 25)
#define ADF4158_RAMP_EN (1UL << 31)
#define ADF4158_POWER_DOWN (1UL << 5)
#define ADF4158_MAX_PFD_HZ 32000000ULL
#define ADF4158_MAX_RF_HZ 6100000000ULL
#define ADF4158_MAX_RF_4_5_HZ 3000000000ULL
#define ADF4158_SYNC_N_WORD (1UL << 15)
#define ADF4158_TX_RAMP_CLK (1UL << 29)
#define ADF4158_MUX_DIGITAL_LOCK (6UL << 27)

static adf4158_status_t last_status = ADF4158_STATUS_OK;
static uint32_t saved_r0;
static bool ramp_configured;

adf4158_status_t adf4158_last_status(void) { return last_status; }

const char *adf4158_status_name(adf4158_status_t status) {
  switch (status) {
  case ADF4158_STATUS_OK:
    return "OK (write-only; lock unverified)";
  case ADF4158_STATUS_INVALID_CONFIG:
    return "invalid configuration";
  case ADF4158_STATUS_PLL_RANGE:
    return "invalid PLL divider/frequency";
  case ADF4158_STATUS_RAMP_TIMING:
    return "ramp timing cannot be represented";
  case ADF4158_STATUS_DEVIATION:
    return "deviation outside register range";
  case ADF4158_STATUS_RAMP_DELAY:
    return "inter-ramp delay outside register range";
  default:
    return "unknown";
  }
}

static void adf4158_write(uint32_t value) {
  LL_GPIO_ResetOutputPin(FREQ_LE_PORT, 1UL << FREQ_LE_PIN);
  LL_GPIO_ResetOutputPin(FREQ_CLK_PORT, 1UL << FREQ_CLK_PIN);
  time_delay_us(1U);

  for (int bit = 31; bit >= 0; --bit) {
    if ((value >> bit) & 1U)
      LL_GPIO_SetOutputPin(FREQ_DATA_PORT, 1UL << FREQ_DATA_PIN);
    else
      LL_GPIO_ResetOutputPin(FREQ_DATA_PORT, 1UL << FREQ_DATA_PIN);
    time_delay_us(1U);

    LL_GPIO_SetOutputPin(FREQ_CLK_PORT, 1UL << FREQ_CLK_PIN);
    time_delay_us(1U);

    LL_GPIO_ResetOutputPin(FREQ_CLK_PORT, 1UL << FREQ_CLK_PIN);
    time_delay_us(1U);
  }

  LL_GPIO_SetOutputPin(FREQ_LE_PORT, 1UL << FREQ_LE_PIN);
  time_delay_us(1U);
  LL_GPIO_ResetOutputPin(FREQ_LE_PORT, 1UL << FREQ_LE_PIN);
}

/* Frequency calculations use N-divider units of 2^-25 and the exact PFD
   ratio. Even at the 6.1 GHz RF limit, Hz * 2^25 * 64 fits in uint64_t. */
typedef struct {
  uint64_t ref, scale;
  uint32_t denominator;
  uint64_t start_n, min_n, max_n;
  uint64_t min_hz, max_hz;
  uint32_t min_int, max_int;
} frequency_range_t;

typedef struct {
  uint32_t r[8];
  uint32_t r5_second, r6_second;
} register_image_t;

static uint64_t rounded_div(uint64_t a, uint64_t b) {
  return a / b + (a % b >= (b + 1U) / 2U);
}

static bool in_frequency_range(const frequency_range_t *range, int64_t hz) {
  if (hz < (int64_t)range->min_hz || hz > (int64_t)range->max_hz)
    return false;
  uint64_t integer = (uint64_t)hz * range->denominator / range->ref;
  return integer >= range->min_int && integer <= range->max_int;
}

static adf4158_status_t carrier_registers(const adf4158_fixed_config_t *cfg,
                                          frequency_range_t *range,
                                          register_image_t *image) {
  if (!cfg || !cfg->reference_hz || cfg->reference_hz > 260000000U ||
      !cfg->r_counter || cfg->r_counter > 32U || cfg->cp_current > 15U ||
      (cfg->reference_doubler && cfg->reference_hz > 16000000U))
    return ADF4158_STATUS_PLL_RANGE;

  range->ref = (uint64_t)cfg->reference_hz * (cfg->reference_doubler ? 2U : 1U);
  range->denominator = cfg->r_counter * (cfg->reference_div2 ? 2U : 1U);
  range->scale = ADF4158_MODULUS * range->denominator;
  if (range->ref > ADF4158_MAX_PFD_HZ * range->denominator)
    return ADF4158_STATUS_PLL_RANGE;
  range->min_hz = 500000000ULL;
  range->max_hz =
      cfg->prescaler_8_9 ? ADF4158_MAX_RF_HZ : ADF4158_MAX_RF_4_5_HZ;
  if (cfg->min_frequency_hz > range->min_hz)
    range->min_hz = cfg->min_frequency_hz;
  if (cfg->max_frequency_hz && cfg->max_frequency_hz < range->max_hz)
    range->max_hz = cfg->max_frequency_hz;
  if (cfg->frequency_hz < range->min_hz || cfg->frequency_hz > range->max_hz)
    return ADF4158_STATUS_PLL_RANGE;

  range->min_int = cfg->prescaler_8_9 ? 75U : 23U;
  range->max_int = 4095U;
  if (!in_frequency_range(range, (int64_t)cfg->frequency_hz))
    return ADF4158_STATUS_PLL_RANGE;
  range->start_n = rounded_div(cfg->frequency_hz * range->scale, range->ref);
  uint32_t integer = (uint32_t)(range->start_n >> 25);
  /* The ramp accumulator permits an INT excursion of 256 from the start. */
  if (integer + 256U < range->max_int)
    range->max_int = integer + 256U;
  if (integer > range->min_int + 256U)
    range->min_int = integer - 256U;
  range->min_n = (range->min_hz * range->scale + range->ref - 1U) / range->ref;
  range->max_n = range->max_hz * range->scale / range->ref;
  uint64_t min_div = range->min_int * ADF4158_MODULUS;
  uint64_t max_div = (range->max_int + 1U) * ADF4158_MODULUS - 1U;
  if (range->min_n < min_div)
    range->min_n = min_div;
  if (range->max_n > max_div)
    range->max_n = max_div;
  if (range->min_n > range->max_n)
    return ADF4158_STATUS_PLL_RANGE;
  if (range->start_n < range->min_n)
    range->start_n = range->min_n;
  if (range->start_n > range->max_n)
    range->start_n = range->max_n;

  *image = (register_image_t){.r = {0U, 1U, 2U, 3U, 4U, 5U, 6U, 7U},
                              .r5_second = (1U << 23) | 5U,
                              .r6_second = (1U << 23) | 6U};
  image->r[0] = (uint32_t)(range->start_n >> 13) << 3;
  image->r[1] |= (uint32_t)(range->start_n & 0x1FFFU) << 15;
  image->r[2] |= ((uint32_t)cfg->cp_current << 24) |
                 ((uint32_t)cfg->prescaler_8_9 << 22) |
                 ((uint32_t)cfg->reference_div2 << 21) |
                 ((uint32_t)cfg->reference_doubler << 20) |
                 (((uint32_t)cfg->r_counter & 0x1FU) << 15) | (1U << 3);
  image->r[3] |= (uint32_t)cfg->positive_pd << 6;
  return ADF4158_STATUS_OK;
}

static void program(const register_image_t *image, bool ramp) {
  adf4158_stop_ramp();
  adf4158_write(image->r[7]);
  adf4158_write(image->r[6]);
  adf4158_write(image->r6_second);
  adf4158_write(image->r[5]);
  adf4158_write(image->r5_second);
  adf4158_write(image->r[4]);
  /* Rev. I p. 30: pulse counter reset after enabling parabolic mode. */
  if (image->r[5] & (1UL << 28))
    adf4158_write(image->r[3] | (1U << 3));
  for (int i = 3; i >= 0; --i)
    adf4158_write(image->r[i]);
  saved_r0 = image->r[0];
  ramp_configured = ramp;
}

void adf4158_power_down(void) {
  adf4158_stop_ramp();
  adf4158_write(ADF4158_POWER_DOWN | 3U);
  ramp_configured = false;
}

typedef struct {
  int16_t word;
  uint8_t offset;
  uint64_t units;
} deviation_t;

/* Encode a total excursion. weight is the number of equal DEV contributions
   (the triangular number of increments for a parabolic sweep). */
static bool deviation(const frequency_range_t *range, uint32_t span,
                      uint64_t weight, bool negative, uint64_t headroom,
                      deviation_t *out) {
  uint64_t target = rounded_div((uint64_t)span * range->scale, range->ref);
  uint64_t max_span_units = UINT32_MAX * range->scale / range->ref;
  if (headroom > max_span_units)
    headroom = max_span_units;
  uint32_t max_word = negative ? 32768U : 32767U;
  uint64_t best_error = UINT64_MAX;
  for (uint32_t offset = 0U; offset <= 9U; ++offset) { // Rev. I, Figure 28.
    uint64_t stride = weight << offset;
    uint64_t magnitude = rounded_div(target, stride);
    if (!magnitude || magnitude > max_word)
      continue;
    if (magnitude > headroom / stride)
      magnitude = headroom / stride;
    if (!magnitude)
      continue;
    uint64_t units = magnitude * stride;
    uint64_t error = units > target ? units - target : target - units;
    if (error < best_error) {
      best_error = error;
      out->word =
          (int16_t)(negative ? -(int32_t)magnitude : (int32_t)magnitude);
      out->offset = (uint8_t)offset;
      out->units = units;
    }
  }
  return best_error != UINT64_MAX;
}

static uint32_t deviation_bits(deviation_t dev) {
  return ((uint32_t)dev.offset << 19) | ((uint32_t)(uint16_t)dev.word << 3);
}

static uint64_t frequency_hz(const frequency_range_t *range, uint64_t units) {
  return rounded_div(units * range->ref, range->scale);
}

static adf4158_status_t fixed_registers(const adf4158_fixed_config_t *cfg,
                                        bool keyed, uint32_t shift_hz,
                                        uint32_t *actual_hz,
                                        register_image_t *image) {
  frequency_range_t range;
  adf4158_status_t status = carrier_registers(cfg, &range, image);
  if (status != ADF4158_STATUS_OK)
    return status;
  image->r[0] |= ADF4158_MUX_DIGITAL_LOCK;
  deviation_t shift = {0};
  if (keyed && shift_hz) {
    int64_t center = (int64_t)cfg->frequency_hz;
    if (!in_frequency_range(&range, center - shift_hz) ||
        !in_frequency_range(&range, center + shift_hz))
      return ADF4158_STATUS_PLL_RANGE;
    uint64_t lower = range.start_n - range.min_n;
    uint64_t upper = range.max_n - range.start_n;
    if (!deviation(&range, shift_hz, 1U, false, lower < upper ? lower : upper,
                   &shift))
      return ADF4158_STATUS_DEVIATION;
    image->r[5] |= deviation_bits(shift);
    image->r[3] |= 1U << 8;
  } else if (keyed) {
    image->r[3] |= 1U << 9;
  }
  if (actual_hz)
    *actual_hz = (uint32_t)frequency_hz(&range, shift.units);
  return ADF4158_STATUS_OK;
}

adf4158_status_t adf4158_validate_fixed(const adf4158_fixed_config_t *cfg) {
  register_image_t image;
  return fixed_registers(cfg, false, 0U, 0, &image);
}

adf4158_status_t adf4158_validate_keying(const adf4158_fixed_config_t *cfg,
                                         uint32_t fsk_hz, uint32_t *actual_hz) {
  register_image_t image;
  return fixed_registers(cfg, true, fsk_hz, actual_hz, &image);
}

bool adf4158_program_fixed(const adf4158_fixed_config_t *cfg) {
  register_image_t image;
  last_status = fixed_registers(cfg, false, 0U, 0, &image);
  if (last_status == ADF4158_STATUS_OK)
    program(&image, false);
  return last_status == ADF4158_STATUS_OK;
}

bool adf4158_program_keying(const adf4158_fixed_config_t *cfg, uint32_t fsk_hz,
                            uint32_t *actual_hz) {
  register_image_t image;
  last_status = fixed_registers(cfg, true, fsk_hz, actual_hz, &image);
  if (last_status == ADF4158_STATUS_OK)
    program(&image, false);
  return last_status == ADF4158_STATUS_OK;
}

// Convert ticks/ref seconds without overflowing the nanosecond numerator.
static uint64_t duration_ns(uint64_t ticks, uint64_t ref) {
  return ticks / ref * 1000000000ULL +
         rounded_div(ticks % ref * 1000000000ULL, ref);
}

static adf4158_status_t ramp_clock(const adf4158_ramp_config_t *cfg,
                                   const frequency_range_t *range,
                                   register_image_t *image,
                                   adf4158_ramp_result_t *result) {
  result->clk1 = 1U;
  uint32_t steps = cfg->steps;
  if (cfg->parabolic && cfg->mode == ADF4158_RAMP_TRIANGLE)
    ++steps; // One extra increment before reversing on a parabolic triangle.
  uint32_t clocks = steps * (cfg->fsk_hz ? 2U : 1U);
  if (cfg->external_step_hz) {
    if (cfg->chirp_us || cfg->delay_us || cfg->fsk_hz ||
        (uint64_t)cfg->external_step_hz * range->denominator > range->ref)
      return ADF4158_STATUS_RAMP_TIMING;
    result->step_ns = duration_ns(1U, cfg->external_step_hz);
    result->chirp_ns = duration_ns(clocks, cfg->external_step_hz);
    return ADF4158_STATUS_OK;
  }

  uint64_t numerator = (uint64_t)cfg->chirp_us * range->ref;
  uint64_t denominator = (uint64_t)clocks * range->denominator * 1000000ULL;
  uint64_t target = rounded_div(numerator, denominator);
  if (numerator < denominator || target > 4095U * 4095U)
    return ADF4158_STATUS_RAMP_TIMING;

  /* Choose the closest achievable product of the two 12-bit dividers.
     Prefer a large CLK1 when products tie so R7 can encode longer delays. */
  uint64_t best_error = UINT64_MAX;
  uint32_t ticks = 0U;
  for (uint32_t c2 = 1U; c2 <= 4095U; ++c2) {
    uint32_t c1 = (uint32_t)rounded_div(numerator, denominator * c2);
    if (c1 > 4095U)
      c1 = 4095U;
    if (!c1)
      break;
    uint32_t product = c1 * c2;
    uint64_t encoded = product * denominator;
    uint64_t error =
        encoded > numerator ? encoded - numerator : numerator - encoded;
    if (error < best_error) {
      best_error = error;
      result->clk1 = (uint16_t)c1;
      result->clk2 = (uint16_t)c2;
      ticks = product;
      if (product == target)
        break;
    }
  }
  image->r[2] = (image->r[2] & ~(4095UL << 3)) | ((uint32_t)result->clk1 << 3);
  image->r[4] |= (3U << 19) | ((uint32_t)result->clk2 << 7);
  uint64_t step_cycles = (uint64_t)ticks * range->denominator;
  result->step_ns = duration_ns(step_cycles, range->ref);
  result->chirp_ns = duration_ns(step_cycles * clocks, range->ref);

  if (cfg->delay_us) {
    uint64_t requested = (uint64_t)cfg->delay_us * range->ref;
    uint32_t divisor = 1U;
    uint64_t word =
        rounded_div(requested, (uint64_t)range->denominator * 1000000ULL);
    if (word > 4095U) {
      divisor = result->clk1;
      word = rounded_div(requested,
                         (uint64_t)range->denominator * divisor * 1000000ULL);
    }
    if (!word || word > 4095U)
      return ADF4158_STATUS_RAMP_DELAY;
    if (!cfg->saw_timed_by_txdata)
      image->r[7] |= (1U << 17) | ((uint32_t)(divisor != 1U) << 16) |
                     ((uint32_t)word << 3);
    result->delay_ns =
        duration_ns(word * divisor * range->denominator, range->ref);
  }
  return ADF4158_STATUS_OK;
}

static adf4158_status_t ramp_registers(const adf4158_ramp_config_t *cfg,
                                       register_image_t *image,
                                       adf4158_ramp_result_t *out) {
  if (!cfg || !cfg->steps || cfg->steps > 0xFFFFFU || !cfg->bandwidth_hz ||
      (unsigned)cfg->mode > ADF4158_RAMP_SINGLE ||
      (cfg->delay_us && cfg->mode != ADF4158_RAMP_SAWTOOTH))
    return ADF4158_STATUS_INVALID_CONFIG;
  if (cfg->saw_timed_by_txdata &&
      (cfg->mode != ADF4158_RAMP_SAWTOOTH || cfg->external_step_hz ||
       cfg->fsk_hz))
    return ADF4158_STATUS_RAMP_TIMING;
  if (cfg->second_steps || cfg->second_bandwidth_hz) {
    if (!cfg->second_steps || cfg->second_steps > 0xFFFFFU ||
        !cfg->second_bandwidth_hz || cfg->mode != ADF4158_RAMP_TRIANGLE ||
        cfg->parabolic || cfg->fsk_hz)
      return ADF4158_STATUS_INVALID_CONFIG;
  }
  if (cfg->parabolic && (cfg->fsk_hz || (cfg->mode != ADF4158_RAMP_TRIANGLE &&
                                         cfg->mode != ADF4158_RAMP_SINGLE)))
    return ADF4158_STATUS_INVALID_CONFIG;

  frequency_range_t range;
  adf4158_status_t status = carrier_registers(&cfg->pll, &range, image);
  if (status != ADF4158_STATUS_OK)
    return status;
  int64_t start = (int64_t)cfg->pll.frequency_hz;
  int64_t span = cfg->bandwidth_hz > cfg->second_bandwidth_hz
                     ? cfg->bandwidth_hz
                     : cfg->second_bandwidth_hz;
  int64_t low = cfg->descending ? start - span : start;
  int64_t high = cfg->descending ? start : start + span;
  bool shift_down = cfg->fsk_hz < 0;
  if (shift_down)
    low += cfg->fsk_hz;
  else
    high += cfg->fsk_hz;
  if (!in_frequency_range(&range, low) || !in_frequency_range(&range, high))
    return ADF4158_STATUS_PLL_RANGE;

  adf4158_ramp_result_t result = {0};
  status = ramp_clock(cfg, &range, image, &result);
  if (status != ADF4158_STATUS_OK)
    return status;
  result.interval_ns = result.chirp_ns + result.delay_ns;

  deviation_t first = {0}, second = {0};
  uint64_t lower = range.start_n - range.min_n;
  uint64_t upper = range.max_n - range.start_n;
  if (cfg->fsk_hz) {
    uint32_t magnitude =
        (uint32_t)(shift_down ? -(int64_t)cfg->fsk_hz : cfg->fsk_hz);
    if (!deviation(&range, magnitude, 1U, shift_down,
                   shift_down ? lower : upper, &second))
      return ADF4158_STATUS_DEVIATION;
    if (shift_down)
      lower -= second.units;
    else
      upper -= second.units;
  }
  uint64_t headroom = cfg->descending ? lower : upper;
  uint64_t weight = cfg->steps;
  if (cfg->parabolic) {
    /* Rev. I, p. 30: triangular parabolic mode has one extra increment. */
    if (cfg->mode == ADF4158_RAMP_TRIANGLE)
      ++weight;
    weight = weight * (weight + 1U) / 2U;
  }
  if (!deviation(&range, cfg->bandwidth_hz, weight, cfg->descending, headroom,
                 &first) ||
      (cfg->second_steps &&
       !deviation(&range, cfg->second_bandwidth_hz, cfg->second_steps,
                  cfg->descending, headroom, &second)))
    return ADF4158_STATUS_DEVIATION;

  bool external_clock = cfg->external_step_hz || cfg->saw_timed_by_txdata;
  uint32_t flags = (external_clock ? ADF4158_TX_RAMP_CLK : 0U) |
                   ((uint32_t)cfg->parabolic << 28) |
                   ((uint32_t)(cfg->fsk_hz != 0U) << 25) |
                   ((uint32_t)(cfg->second_steps != 0U) << 24);
  image->r[3] |= ADF4158_SYNC_N_WORD | ((uint32_t)cfg->mode << 10);
  image->r[5] |= flags | deviation_bits(first);
  image->r5_second |= flags | deviation_bits(second);
  image->r[6] |= cfg->steps << 3;
  image->r6_second |= cfg->second_steps << 3;

  result.deviation = first.word;
  result.deviation_offset = first.offset;
  result.step_hz = (uint32_t)frequency_hz(&range, first.units / weight);
  result.bandwidth_hz = (uint32_t)frequency_hz(&range, first.units);
  uint64_t excursion = first.units;
  if (cfg->second_steps) {
    result.second_bandwidth_hz = (uint32_t)frequency_hz(&range, second.units);
    if (second.units > excursion)
      excursion = second.units;
  } else if (cfg->fsk_hz) {
    int32_t fsk = (int32_t)frequency_hz(&range, second.units);
    result.fsk_hz = shift_down ? -fsk : fsk;
  }
  uint64_t min_n = range.start_n - (cfg->descending ? excursion : 0U);
  uint64_t max_n = range.start_n + (cfg->descending ? 0U : excursion);
  if (shift_down)
    min_n -= second.units;
  else if (cfg->fsk_hz)
    max_n += second.units;
  result.min_frequency_hz = frequency_hz(&range, min_n);
  result.max_frequency_hz = frequency_hz(&range, max_n);
  if (out)
    *out = result;
  return ADF4158_STATUS_OK;
}

adf4158_status_t adf4158_validate_ramp(const adf4158_ramp_config_t *cfg,
                                       adf4158_ramp_result_t *result) {
  register_image_t image;
  return ramp_registers(cfg, &image, result);
}

bool adf4158_program_ramp(const adf4158_ramp_config_t *cfg,
                          adf4158_ramp_result_t *result) {
  register_image_t image;
  last_status = ramp_registers(cfg, &image, result);
  if (last_status == ADF4158_STATUS_OK)
    program(&image, true);
  return last_status == ADF4158_STATUS_OK;
}

void adf4158_stop_ramp(void) {
  if (ramp_configured)
    adf4158_write(saved_r0);
}

void adf4158_start_ramp(void) {
  if (ramp_configured) {
    adf4158_write(saved_r0);
    adf4158_write(saved_r0 | ADF4158_RAMP_EN);
  }
}
