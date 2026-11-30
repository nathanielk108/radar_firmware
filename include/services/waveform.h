#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum {
  WAVEFORM_CW,
  WAVEFORM_SAW,
  WAVEFORM_TRIANGLE,
  WAVEFORM_SINGLE_SAW,
  WAVEFORM_SINGLE,
  WAVEFORM_FSK,
  WAVEFORM_PSK
} waveform_mode_t;

typedef struct {
  waveform_mode_t mode;
  uint64_t start_hz;
  int32_t span_hz; /* Negative sweeps down from start_hz. */
  uint32_t steps;
  uint32_t duration_us; /* Requested first leg. */
  uint32_t delay_us;
  uint32_t second_steps;
  uint32_t second_span_hz; /* Alternate triangle, from the same start. */
  int32_t fsk_hz; /* Signed ramp offset, positive carrier-keying deviation. */
  bool parabolic;
  uint32_t symbol_bits; /* Repeating word, MSB of symbol_count bits first. */
  uint8_t symbol_count;
  uint16_t symbol_us;
} waveform_config_t;

typedef struct {
  uint64_t min_hz, max_hz;
  uint64_t duration_ns, delay_ns;
  uint32_t span_hz, second_span_hz;
  int32_t fsk_hz;
} waveform_result_t;

/* Capture services must leave the shared PLL and TIM2 alone during playback. */
bool waveform_owns_pll(void);
