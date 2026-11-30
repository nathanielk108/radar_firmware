#include "console_pll.h"
#include "system/firmware.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

static const char *const mode_names[] = {
    [WAVEFORM_CW] = "cw",
    [WAVEFORM_SAW] = "saw",
    [WAVEFORM_TRIANGLE] = "triangle",
    [WAVEFORM_SINGLE_SAW] = "single-saw",
    [WAVEFORM_SINGLE] = "single",
    [WAVEFORM_FSK] = "fsk",
    [WAVEFORM_PSK] = "psk",
};

static bool unsigned_hz(const char *text, uint64_t *value) {
  if (text[0] < '0' || text[0] > '9')
    return false;
  char *end;
  errno = 0;
  *value = strtoull(text, &end, 10);
  return !*end && errno != ERANGE;
}

static bool unsigned_value(const char *text, uint32_t *value) {
  uint64_t n;
  if (!unsigned_hz(text, &n) || n > UINT32_MAX)
    return false;
  *value = (uint32_t)n;
  return true;
}

static bool signed_hz(const char *text, int32_t *span) {
  bool negative = text[0] == '-';
  if (negative || text[0] == '+')
    ++text;
  uint32_t n;
  if (!unsigned_value(text, &n) || n > INT32_MAX)
    return false;
  *span = negative ? -(int32_t)n : (int32_t)n;
  return true;
}

static bool parse_symbols(size_t argc, const char *const argv[],
                          waveform_config_t *config) {
  bool fsk = config->mode == WAVEFORM_FSK;
  uint32_t symbol_us;
  if (argc != (fsk ? 5U : 4U) || !unsigned_hz(argv[1], &config->start_hz) ||
      (fsk && (!signed_hz(argv[2], &config->fsk_hz) || config->fsk_hz <= 0)) ||
      !unsigned_value(argv[argc - 2U], &symbol_us) || !symbol_us ||
      symbol_us > UINT16_MAX)
    return false;
  const char *bits = argv[argc - 1U];
  size_t count = strlen(bits);
  if (!count || count > 32U)
    return false;
  for (size_t i = 0; i < count; ++i) {
    if (bits[i] != '0' && bits[i] != '1')
      return false;
    config->symbol_bits =
        (config->symbol_bits << 1) | (uint32_t)(bits[i] - '0');
  }
  config->symbol_count = (uint8_t)count;
  config->symbol_us = (uint16_t)symbol_us;
  return true;
}

static bool parse(size_t argc, const char *const argv[],
                  waveform_config_t *config) {
  if (!argc)
    return false;
  size_t mode = 0U;
  while (mode < sizeof(mode_names) / sizeof(mode_names[0]) &&
         strcmp(argv[0], mode_names[mode]))
    ++mode;
  if (mode == sizeof(mode_names) / sizeof(mode_names[0]))
    return false;
  config->mode = (waveform_mode_t)mode;
  if (config->mode == WAVEFORM_CW) {
    config->start_hz = FIRMWARE_WAVEFORM_CW_HZ;
    return argc == 1U ||
           (argc == 2U && unsigned_hz(argv[1], &config->start_hz));
  }
  if (config->mode == WAVEFORM_FSK || config->mode == WAVEFORM_PSK)
    return parse_symbols(argc, argv, config);
  if (argc < 5U || !unsigned_hz(argv[1], &config->start_hz) ||
      !signed_hz(argv[2], &config->span_hz) ||
      !unsigned_value(argv[3], &config->steps) ||
      !unsigned_value(argv[4], &config->duration_us))
    return false;
  if (argc == 5U)
    return true;
  if (argc == 6U && !strcmp(argv[5], "parabolic")) {
    config->parabolic = true;
    return true;
  }
  if (argc == 7U && !strcmp(argv[5], "delay"))
    return unsigned_value(argv[6], &config->delay_us) && config->delay_us != 0U;
  if (argc == 7U && !strcmp(argv[5], "fsk"))
    return signed_hz(argv[6], &config->fsk_hz) && config->fsk_hz != 0;
  return argc == 8U && !strcmp(argv[5], "dual") &&
         unsigned_value(argv[6], &config->second_span_hz) &&
         config->second_span_hz != 0U &&
         unsigned_value(argv[7], &config->second_steps) &&
         config->second_steps != 0U;
}

static void usage(console_pll_reply_t reply) {
  reply("Configure while stopped. Use pll start | pll stop (or pll off) | "
        "pll status");
  reply("pll cw [start_hz]");
  reply("pll fsk <center_hz> <deviation_hz> <symbol_us> <bits> | "
        "pll psk <center_hz> <symbol_us> <bits>");
  reply("pll saw|triangle|single-saw|single <start_hz> <signed_span_hz> "
        "<steps> <duration_us> [delay <us>|parabolic|dual <span2_hz> "
        "<steps2>|fsk <signed_offset_hz>]");
}

static void show(const waveform_config_t *config,
                 const waveform_result_t *result, console_pll_reply_t reply) {
  // newlib-nano printf accepts 32-bit integer arguments on this target.
  reply("PLL %s state=%s min_mhz=%lu.%06lu max_mhz=%lu.%06lu",
        mode_names[config->mode],
        firmware_waveform_active() ? "active" : "stopped",
        (unsigned long)(result->min_hz / 1000000U),
        (unsigned long)(result->min_hz % 1000000U),
        (unsigned long)(result->max_hz / 1000000U),
        (unsigned long)(result->max_hz % 1000000U));
  if (config->mode == WAVEFORM_CW)
    return;
  if (config->mode == WAVEFORM_FSK || config->mode == WAVEFORM_PSK) {
    char bits[33];
    for (unsigned i = 0; i < config->symbol_count; ++i) {
      unsigned shift = config->symbol_count - 1U - i;
      bits[i] = ((config->symbol_bits >> shift) & 1U) ? '1' : '0';
    }
    bits[config->symbol_count] = '\0';
    reply("bits=%s symbol_us=%u fsk_hz=%ld", bits, (unsigned)config->symbol_us,
          (long)result->fsk_hz);
    return;
  }
  reply(
      "steps=%lu span_hz=%ld duration_us=%lu.%03lu delay_us=%lu.%03lu "
      "parabolic=%u steps2=%lu span2_hz=%lu fsk_hz=%ld",
      (unsigned long)config->steps,
      (long)(config->span_hz < 0 ? -(int64_t)result->span_hz : result->span_hz),
      (unsigned long)(result->duration_ns / 1000U),
      (unsigned long)(result->duration_ns % 1000U),
      (unsigned long)(result->delay_ns / 1000U),
      (unsigned long)(result->delay_ns % 1000U), (unsigned)config->parabolic,
      (unsigned long)config->second_steps,
      (unsigned long)result->second_span_hz, (long)result->fsk_hz);
}

void console_pll_command(size_t argc, const char *const argv[],
                         console_pll_reply_t reply) {
  waveform_config_t config = {0};
  waveform_result_t result;
  if (argc == 1U && !strcmp(argv[0], "status")) {
    if (firmware_waveform_status(&config, &result))
      show(&config, &result, reply);
    else
      reply("PLL waveform unconfigured");
  } else if (argc == 1U && !strcmp(argv[0], "start")) {
    const char *error = firmware_waveform_start();
    if (error)
      reply("PLL waveform: %s", error);
    else
      reply("PLL waveform started");
  } else if (argc == 1U &&
             (!strcmp(argv[0], "stop") || !strcmp(argv[0], "off"))) {
    firmware_waveform_stop();
    reply("PLL waveform stopped");
  } else if (parse(argc, argv, &config)) {
    const char *error = firmware_waveform_configure(&config, &result);
    if (error)
      reply("PLL waveform: %s", error);
    else
      show(&config, &result, reply);
  } else {
    usage(reply);
  }
}
