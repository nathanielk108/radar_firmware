/* Native lifecycle/transport test. No ADC or acquisition implementation is
 * linked: cc -std=c11 -Iinclude tests/scope_sweep.c src/app/scope_sweep.c -o scope_test */
#include "app/scope_sweep.h"
#include "app/motion_usb.h"
#include "board/board_freq.h"
#include "board/board_gain.h"
#include "board/board_power.h"
#include "board/board_timer.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/motion.h"
#include "services/usb_charge.h"
#include "system/firmware.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

const adf4158_ramp_config_t board_adf4158_ramp = {
    .pll = {.frequency_hz = 5705000000ULL}, .steps = 254, .external_step_hz = 800000};
static uint32_t now;
static bool connected = true, room = true, imus = true, existing_rf, reserved;
static bool rf_request, gain, pll, prepared, running, hw_done, hw_error;
static bool motion, ending, motion_ok;
static bool unplug_during_settle;
static unsigned charge_polls, usb_polls;
static unsigned observed, output_count;
static char output[8][200];

uint32_t time_ms(void) { return now; }
bool time_expired(uint32_t start, uint32_t period) { return now - start >= period; }
bool usb_console_connected(void) { return connected; }
bool usb_console_write_bytes(const char *s, size_t n) {
  if (!room) return false;
  assert(output_count < 8 && n < sizeof(output[0]));
  memcpy(output[output_count], s, n);
  output[output_count++][n] = 0;
  return true;
}
bool motion_ready(motion_sensor_t id) { return id == MOTION_ISM330IS || imus; }
bool motion_usb_active(void) { return motion; }
bool motion_usb_begin(uint32_t ms) {
  assert(!ms && !motion && output_count == 1 && !running);
  ending = motion_ok = false;
  return motion = true;
}
void motion_usb_end(void) { ending = true; }
void motion_usb_abort(void) { motion = motion_ok = false; }
bool motion_usb_succeeded(void) { return motion_ok; }
bool firmware_capture_reserve(void) {
  if (reserved) return false;
  return reserved = true;
}
void firmware_capture_release(void) {
  assert(reserved && !running && !pll && !rf_request && !gain);
  reserved = false;
}
firmware_status_t firmware_status(void) { return (firmware_status_t){.radar_ready = existing_rf}; }
bool usb_charge_connector_present(void) { return connected; }
void usb_task(bool present) {
  assert(!motion && !running && !gain && present == connected);
  ++usb_polls;
}
void usb_charge_task(void) {
  assert(usb_polls == charge_polls + 1U);
  ++charge_polls;
  if (unplug_during_settle) connected = false;
}
void board_rf_power_on_serviced(void (*service)(void)) {
  assert(!existing_rf && service && reserved);
  rf_request = true;
  service();
  service();
}
void board_rf_power_off(void) { assert(rf_request && !gain); rf_request = false; }
void board_gain_init(void) { assert(rf_request); gain = true; }
void board_gain_disable(void) { assert(gain); gain = false; }
bool board_timer_scope_prepare(const board_chirp_timing_t *t) {
  assert(reserved && !running && !t->adc_start_ticks && t->step_count == 254);
  assert(t->step_period_ticks == 300 && t->step_high_ticks == 150 &&
         t->end_ticks == 120000 && t->reset_ticks == 76500 && t->chirp_count == 2);
  observed = 0;
  hw_done = hw_error = false;
  return prepared = true;
}
bool adf4158_program_ramp(const adf4158_ramp_config_t *p, adf4158_ramp_result_t *out) {
  assert((existing_rf || (rf_request && gain)) && prepared);
  assert(p->mode == ADF4158_RAMP_SAWTOOTH && p->pll.max_frequency_hz == BOARD_RADAR_TX_MAX_HZ);
  out->step_hz = 767708;
  return true;
}
void adf4158_start_ramp(void) { assert(prepared); pll = true; }
void adf4158_power_down(void) { pll = false; }
void board_timer_chirp_start(void) {
  assert(motion && !ending && pll && prepared);
  running = true;
}
bool board_timer_chirp_has_error(void) { return hw_error; }
bool board_timer_chirp_complete(void) { return hw_done; }
bool board_timer_txdata_stop(void) { prepared = running = false; return true; }
uint16_t board_timer_scope_marker_count(void) { return (uint16_t)observed; }
uint32_t board_timer_scope_marker_us(uint16_t i) {
  assert(i < observed);
  return UINT32_MAX - 10U + i * 500U;
}

static void start(void) {
  output_count = 0;
  assert(!scope_sweep_start(2U, 500U));
  room = false;
  scope_sweep_poll();
  assert(!motion && !output_count && !running);
  room = true;
  scope_sweep_poll();
  assert(!strcmp(output[0], "# scope_sweep=1,chirps=2,interval_us=500,"
                 "start_hz=5705000000,step_hz=767708,steps=254,step_rate_hz=800000,"
                 "marker=last_step_fall,clock=tim5_us\r\n"));
  now += BOARD_PLL_SETTLE_MS - 1U;
  scope_sweep_poll();
  assert(!running);
  ++now;
  scope_sweep_poll();
  assert(running);
}

static void finish(const char *footer, bool success) {
  scope_sweep_poll();
  assert(!running && !rf_request && !gain && !pll && ending && reserved);
  for (unsigned i = 0; i <= observed; ++i)
    scope_sweep_poll();
  assert(reserved && output_count == observed + 1);
  if (observed)
    assert(!strcmp(output[1], "# scope_marker=1,t_us=4294967285\r\n"));
  if (observed == 2)
    assert(!strcmp(output[2], "# scope_marker=2,t_us=489\r\n"));
  motion = false;
  motion_ok = success;
  scope_sweep_poll();
  assert(!scope_sweep_active() && !reserved && !strcmp(output[output_count-1], footer));
}

int main(void) {
  imus = false;
  assert(scope_sweep_start(2, 500) && !reserved);
  imus = true;
  assert(scope_sweep_start(65, 500) && scope_sweep_start(1, 499) && !reserved);
  motion = true;
  assert(scope_sweep_start(2, 500) && !reserved);
  motion = false;
  start();
  observed = 2; hw_done = true;
  finish("# scope_status=complete,markers=2\r\n", true);
  assert(usb_polls == 2U && charge_polls == 2U);
  unplug_during_settle = true;
  assert(scope_sweep_start(2, 500) && !reserved && !rf_request && !gain && !pll);
  connected = true;
  unplug_during_settle = false;
  existing_rf = true;
  start();
  observed = 1;
  scope_sweep_stop();
  finish("# scope_status=stopped,markers=1\r\n", true);
  start();
  observed = 1; hw_error = true;
  finish("# scope_status=error,markers=1\r\n", true);
  start();
  observed = 2; hw_done = true;
  finish("# scope_status=error,markers=2\r\n", false);
  start();
  now += 22;
  finish("# scope_status=error,markers=0\r\n", true);
  start();
  connected = false;
  scope_sweep_poll();
  assert(!reserved && !running && !motion && output_count == 1);
  assert(usb_polls == 4U && charge_polls == 4U);
  return 0;
}
