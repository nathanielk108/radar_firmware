#include "waveform_internal.h"

#include "board/board_freq.h"
#include "board/board_timer.h"
#include "platform/clock.h"
#include "platform/time.h"
#include <stddef.h>

typedef enum {
  WAVE_UNCONFIGURED,
  WAVE_STOPPED,
  WAVE_SETTLING,
  WAVE_OUTPUT
} waveform_phase_t;
static waveform_phase_t wave_phase;
static waveform_config_t current_waveform;
static waveform_result_t settings;
static uint32_t started_ms;
static uint32_t step_ticks, delay_ticks;

static bool keyed(waveform_mode_t mode) {
  return mode == WAVEFORM_FSK || mode == WAVEFORM_PSK;
}

static bool timed_saw(const waveform_config_t *config) {
  return config->mode == WAVEFORM_SAW && !config->fsk_hz;
}

static adf4158_fixed_config_t carrier_settings(const waveform_config_t *config) {
  adf4158_fixed_config_t pll = board_adf4158_ramp.pll;
  pll.frequency_hz = config->start_hz;
  return pll;
}

static const char *validate_carrier(const waveform_config_t *config,
                                    waveform_result_t *result) {
  if (config->span_hz || config->steps || config->duration_us ||
      config->delay_us || config->second_steps || config->second_span_hz ||
      config->parabolic)
    return "ramp settings require a ramp mode";
  uint32_t shift = 0U;
  adf4158_fixed_config_t pll = carrier_settings(config);
  adf4158_status_t status;
  if (config->mode == WAVEFORM_CW) {
    if (config->symbol_count || config->symbol_bits || config->symbol_us ||
        config->fsk_hz)
      return "CW takes only the carrier frequency";
    status = adf4158_validate_fixed(&pll);
  } else {
    if (!config->symbol_count || config->symbol_count > 32U ||
        !config->symbol_us ||
        (config->symbol_count < 32U &&
         config->symbol_bits >> config->symbol_count))
      return "invalid symbol pattern or period";
    if (config->mode == WAVEFORM_FSK ? config->fsk_hz <= 0
                                     : config->fsk_hz != 0)
      return "a positive frequency offset is required for FSK only";
    status = adf4158_validate_keying(&pll, (uint32_t)config->fsk_hz, &shift);
  }
  if (status != ADF4158_STATUS_OK)
    return adf4158_status_name(status);
  *result = (waveform_result_t){
      .min_hz = pll.frequency_hz - shift,
      .max_hz = pll.frequency_hz + shift,
      .fsk_hz = shift,
  };
  return NULL;
}

static adf4158_ramp_config_t ramp_settings(const waveform_config_t *config) {
  static const adf4158_ramp_mode_t modes[] = {
      [WAVEFORM_SAW] = ADF4158_RAMP_SAWTOOTH,
      [WAVEFORM_TRIANGLE] = ADF4158_RAMP_TRIANGLE,
      [WAVEFORM_SINGLE_SAW] = ADF4158_RAMP_SINGLE_SAWTOOTH,
      [WAVEFORM_SINGLE] = ADF4158_RAMP_SINGLE,
  };
  return (adf4158_ramp_config_t){
      .pll = carrier_settings(config),
      .mode = modes[config->mode],
      .descending = config->span_hz < 0,
      .bandwidth_hz =
          config->span_hz < 0 ? -(int64_t)config->span_hz : config->span_hz,
      .steps = config->steps,
      .chirp_us = config->duration_us,
      .delay_us = config->delay_us,
      .second_steps = config->second_steps,
      .second_bandwidth_hz = config->second_span_hz,
      .fsk_hz = config->fsk_hz,
      .parabolic = config->parabolic,
      .saw_timed_by_txdata = timed_saw(config),
  };
}

static uint64_t ticks_from_ns(uint64_t ns) {
  _Static_assert(PLATFORM_APB_TIMER_HZ % 1000000U == 0U, "timer clock");
  return (ns * (PLATFORM_APB_TIMER_HZ / 1000000U) + 500U) / 1000U;
}

static const char *validate_ramp(const waveform_config_t *config,
                                 waveform_result_t *result) {
  if (config->symbol_count || config->symbol_bits || config->symbol_us)
    return "symbol settings require FSK or PSK";
  adf4158_ramp_config_t ramp = ramp_settings(config);
  adf4158_ramp_result_t actual;
  adf4158_status_t status = adf4158_validate_ramp(&ramp, &actual);
  if (status != ADF4158_STATUS_OK)
    return adf4158_status_name(status);
  *result = (waveform_result_t){
      .min_hz = actual.min_frequency_hz,
      .max_hz = actual.max_frequency_hz,
      .duration_ns = actual.chirp_ns,
      .delay_ns = actual.delay_ns,
      .span_hz = actual.bandwidth_hz,
      .second_span_hz = actual.second_bandwidth_hz,
      .fsk_hz = actual.fsk_hz,
  };
  return NULL;
}

bool waveform_owns_pll(void) {
  return wave_phase == WAVE_SETTLING || wave_phase == WAVE_OUTPUT;
}

bool waveform_status(waveform_config_t *config, waveform_result_t *result) {
  if (wave_phase == WAVE_UNCONFIGURED)
    return false;
  if (config)
    *config = current_waveform;
  if (result)
    *result = settings;
  return true;
}

const char *waveform_configure(const waveform_config_t *config,
                               waveform_result_t *result) {
  if (waveform_owns_pll())
    return "stop the waveform before configuring";
  if (!config || (unsigned)config->mode > WAVEFORM_PSK)
    return "invalid waveform";
  waveform_result_t actual;
  const char *error = config->mode == WAVEFORM_CW || keyed(config->mode)
                          ? validate_carrier(config, &actual)
                          : validate_ramp(config, &actual);
  if (error)
    return error;
  current_waveform = *config;
  settings = actual;
  wave_phase = WAVE_STOPPED;
  if (result)
    *result = actual;
  return NULL;
}

const char *waveform_start(void) {
  if (wave_phase == WAVE_UNCONFIGURED)
    return "configure a waveform first";
  if (waveform_owns_pll())
    return "waveform already active";

  /* A capture or RF power cycle may have reprogrammed the idle PLL. */
  bool ok;
  if (current_waveform.mode == WAVEFORM_CW || keyed(current_waveform.mode)) {
    adf4158_fixed_config_t pll = carrier_settings(&current_waveform);
    if (current_waveform.mode == WAVEFORM_CW)
      ok = adf4158_program_fixed(&pll);
    else
      ok = adf4158_program_keying(&pll, (uint32_t)current_waveform.fsk_hz, NULL);
  } else {
    adf4158_ramp_config_t ramp = ramp_settings(&current_waveform);
    adf4158_ramp_result_t actual;
    ok = adf4158_program_ramp(&ramp, &actual);
    if (ok && ramp.saw_timed_by_txdata) {
      uint64_t step = ticks_from_ns(actual.step_ns);
      uint64_t delay = ticks_from_ns(actual.delay_ns);
      if (!step || step > UINT32_MAX || delay > UINT32_MAX) {
        adf4158_power_down();
        return "PLL timing outside the board timer range";
      }
      step_ticks = (uint32_t)step;
      delay_ticks = (uint32_t)delay;
    }
  }
  if (!ok)
    return adf4158_status_name(adf4158_last_status());
  started_ms = time_ms();
  wave_phase =
      current_waveform.mode == WAVEFORM_CW ? WAVE_OUTPUT : WAVE_SETTLING;
  return NULL;
}

void waveform_stop(void) {
  if (!waveform_owns_pll())
    return;
  if (wave_phase == WAVE_OUTPUT &&
      (keyed(current_waveform.mode) || timed_saw(&current_waveform)))
    (void)board_timer_txdata_stop();
  adf4158_power_down();
  wave_phase = WAVE_STOPPED;
}

const char *waveform_poll(void) {
  if (wave_phase == WAVE_SETTLING &&
      time_expired(started_ms, BOARD_PLL_SETTLE_MS)) {
    if (keyed(current_waveform.mode)) {
      if (!board_timer_symbols_start(current_waveform.symbol_bits,
                                     current_waveform.symbol_count,
                                     current_waveform.symbol_us)) {
        waveform_stop();
        return "PLL symbol timer failed to start";
      }
    } else {
      adf4158_start_ramp();
      if (timed_saw(&current_waveform) &&
          !board_timer_saw_start(step_ticks, current_waveform.steps,
                                 delay_ticks)) {
        /* A partial start can own the timer and must release it on failure. */
        (void)board_timer_txdata_stop();
        waveform_stop();
        return "PLL saw timer failed to start";
      }
    }
    wave_phase = WAVE_OUTPUT;
  } else if (wave_phase == WAVE_OUTPUT && keyed(current_waveform.mode) &&
             board_timer_symbols_error()) {
    waveform_stop();
    return "PLL symbol DMA error";
  } else if (wave_phase == WAVE_OUTPUT && timed_saw(&current_waveform) &&
             board_timer_saw_has_error()) {
    waveform_stop();
    return "PLL saw timer DMA error";
  }
  return NULL;
}
