/* Host regression: cc -std=c11 -Iinclude tests/console_waveform.c \
 *   src/system/console_pll.c -o /tmp/console_waveform && /tmp/console_waveform
 */
#include "../src/system/console_pll.h"
#include "system/firmware.h"

#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static unsigned configured_count;
static bool active;
static waveform_config_t request;
static const waveform_result_t result = {
    .min_hz = 5725000000ULL,
    .max_hz = 5875000001ULL,
    .span_hz = 150000000U,
    .duration_ns = 150125U,
};
static char output[512];

const char *firmware_waveform_configure(const waveform_config_t *config,
                                        waveform_result_t *actual) {
  if (active)
    return "busy";
  request = *config;
  *actual = result;
  actual->fsk_hz = config->fsk_hz;
  ++configured_count;
  return NULL;
}

const char *firmware_waveform_start(void) {
  if (!configured_count || active)
    return "cannot start";
  active = true;
  return NULL;
}

bool firmware_waveform_active(void) { return active; }

bool firmware_waveform_status(waveform_config_t *config,
                              waveform_result_t *actual) {
  if (!configured_count)
    return false;
  if (config)
    *config = request;
  if (actual) {
    *actual = result;
    actual->fsk_hz = request.fsk_hz;
  }
  return true;
}

void firmware_waveform_stop(void) { active = false; }

static void reply(const char *format, ...) {
  size_t used = strlen(output);
  va_list args;
  va_start(args, format);
  int n = vsnprintf(output + used, sizeof(output) - used, format, args);
  va_end(args);
  assert(n >= 0 && (size_t)n < sizeof(output) - used);
}

#define COMMAND(...)                                                           \
  do {                                                                         \
    const char *args[] = {__VA_ARGS__};                                        \
    output[0] = '\0';                                                          \
    console_pll_command(sizeof(args) / sizeof(args[0]), args, reply);          \
  } while (0)

int main(void) {
  COMMAND("status");
  assert(strstr(output, "unconfigured"));
  COMMAND("start");
  assert(strstr(output, "cannot start") && !active);
  COMMAND("cw");
  assert(!active && configured_count == 1U && request.mode == WAVEFORM_CW);
  assert(request.start_hz == 5800000000ULL);
  COMMAND("start");
  assert(active);
  COMMAND("status");
  assert(strstr(output, "state=active"));
  COMMAND("cw", "6000000001");
  assert(strstr(output, "busy") && configured_count == 1U);
  COMMAND("stop");
  assert(!active);
  COMMAND("status");
  assert(strstr(output, "state=stopped") && strstr(output, "cw"));
  COMMAND("start");
  assert(active && configured_count == 1U);
  COMMAND("off"); /* Previous stop spelling. */
  assert(!active);
  COMMAND("cw", "6000000001");
  assert(!active && request.start_hz == 6000000001ULL);

  COMMAND("triangle", "5875000000", "-150000000", "120", "150", "dual",
          "100000000", "60");
  assert(request.start_hz == 5875000000ULL && request.span_hz == -150000000);
  assert(request.mode == WAVEFORM_TRIANGLE && request.steps == 120U);
  assert(request.duration_us == 150U && request.second_steps == 60U);
  assert(request.second_span_hz == 100000000U);
  COMMAND("status");
  assert(strstr(output, "min_mhz=5725.000000 max_mhz=5875.000001"));
  assert(strstr(output, "span_hz=-150000000 duration_us=150.125"));
  assert(!active);
  COMMAND("saw", "5800000000", "1000000", "10", "20", "delay", "7");
  assert(request.mode == WAVEFORM_SAW && request.delay_us == 7U);
  COMMAND("single", "5800000000", "1000000", "10", "20", "parabolic");
  assert(request.mode == WAVEFORM_SINGLE && request.parabolic);
  COMMAND("single-saw", "5800000000", "1000000", "10", "20", "fsk", "5000");
  assert(request.mode == WAVEFORM_SINGLE_SAW && request.fsk_hz == 5000U);
  COMMAND("saw", "5800000000", "1000000", "10", "20", "fsk", "-7000");
  assert(request.fsk_hz == -7000);
  COMMAND("status");
  assert(strstr(output, "fsk_hz=-7000"));

  COMMAND("fsk", "5800000000", "50000", "1", "00101");
  assert(request.mode == WAVEFORM_FSK && request.fsk_hz == 50000U);
  assert(request.symbol_us == 1U && request.symbol_count == 5U &&
         request.symbol_bits == 5U);
  COMMAND("status");
  assert(strstr(output, "bits=00101 symbol_us=1"));
  COMMAND("psk", "5800000000", "65535", "10000000000000000000000000000001");
  assert(request.mode == WAVEFORM_PSK && request.symbol_us == 65535U);
  assert(request.symbol_count == 32U && request.symbol_bits == 0x80000001U);
  unsigned valid = configured_count;
  COMMAND("start", "extra");
  assert(!active);
  COMMAND("fsk", "5800000000", "0", "100", "1");
  COMMAND("fsk", "5800000000", "-5000", "100", "1");
  COMMAND("psk", "5800000000", "0", "101");
  COMMAND("psk", "5800000000", "65536", "101");
  COMMAND("psk", "5800000000", "100", "0x10");
  COMMAND("psk", "5800000000", "100", "111111111111111111111111111111111");
  COMMAND("cw", "18446744073709551616");
  COMMAND("cw", "-5800000000");
  COMMAND("cw", "5800000000", "extra");
  COMMAND("triangle", "5800000000", "1Hz", "10", "20");
  COMMAND("triangle", "5800000000", "--1", "10", "20");
  COMMAND("triangle", "5800000000", "2147483648", "10", "20");
  COMMAND("triangle", "5800000000", "10", "4294967296", "20");
  COMMAND("triangle", "5800000000", "10", "10", "20", "dual", "5");
  COMMAND("triangle", "5800000000", "10", "10", "20", "fsk", "0");
  assert(configured_count == valid && !active);
  COMMAND("status");
  assert(strstr(output, "state=stopped") && strstr(output, "psk"));
  return 0;
}
