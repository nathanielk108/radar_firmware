#include "app/scope_sweep.h"

#include "app/motion_usb.h"
#include "board/board_freq.h"
#include "board/board_gain.h"
#include "board/board_power.h"
#include "board/board_timer.h"
#include "platform/clock.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/motion.h"
#include "services/usb_charge.h"
#include "system/firmware.h"

#include <stdio.h>

#define TX_TIMEOUT_MS 5000U
#define TRAIN_TIMEOUT_MARGIN_MS 20U

typedef enum { IDLE, HEADER, SETTLING, RUNNING, DRAIN } phase_t;
static phase_t phase;
static uint16_t count, markers, sent;
static uint32_t period_us, hw_start_ms, tx_progress_ms;
static bool temporary_rf, stopping, motion_started;
static const char *result;
static adf4158_ramp_result_t actual;

_Static_assert(SCOPE_SWEEP_MAX_CHIRPS <= BOARD_CHIRP_MAX_COUNT,
               "scope train must fit the marker DMA buffer");

static bool disarm(void) {
  bool ok = board_timer_txdata_stop();
  adf4158_power_down();
  if (temporary_rf) {
    board_gain_disable();
    board_rf_power_off(); /* Leaves independent manual and LCD rail requests. */
  }
  return ok;
}

static void end_train(const char *outcome) {
  bool timer_ok = disarm();
  markers = board_timer_scope_marker_count(); /* NDTR is stable after stop. */
  result = timer_ok ? outcome : "error";
  if (motion_started)
    motion_usb_end();
  phase = DRAIN;
  tx_progress_ms = time_ms();
}

static void release(void) {
  if (phase != DRAIN)
    (void)disarm();
  if (motion_started && motion_usb_active())
    motion_usb_abort();
  firmware_capture_release();
  phase = IDLE;
}

bool scope_sweep_active(void) { return phase != IDLE; }
void scope_sweep_stop(void) { stopping = true; }

#ifndef BOARD_J1_PIN6_SWO
static void service_rail_startup(void) {
  /* Reached only after USB CDC is open. Keep the normal charger policy and
   * USB transport running without re-entering the command dispatcher. */
  usb_task(usb_charge_connector_present());
  usb_charge_task();
}
#endif

const char *scope_sweep_start(uint32_t chirps, uint32_t interval_us) {
#ifdef BOARD_J1_PIN6_SWO
  (void)chirps;
  (void)interval_us;
  return "Scope marker unavailable: J1 pin 6 is configured for SWO";
#else
  if (!chirps || chirps > SCOPE_SWEEP_MAX_CHIRPS ||
      interval_us < SCOPE_SWEEP_MIN_INTERVAL_US ||
      interval_us > SCOPE_SWEEP_MAX_INTERVAL_US)
    return "Scope sweep requires 1-64 chirps and 500-1000000 us intervals";
  if (scope_sweep_active() || motion_usb_active())
    return "Scope or motion recording busy";
  if (!usb_console_connected())
    return "USB console unavailable";
  if (!motion_ready(MOTION_ISM330IS) || !motion_ready(MOTION_BMI323))
    return "Both IMUs must be available";

  adf4158_ramp_config_t profile = board_adf4158_ramp;
  profile.mode = chirps == 1U ? ADF4158_RAMP_SINGLE : ADF4158_RAMP_SAWTOOTH;
  profile.pll.max_frequency_hz = BOARD_RADAR_TX_MAX_HZ;
  if (!profile.external_step_hz || PLATFORM_APB_TIMER_HZ % profile.external_step_hz ||
      !profile.steps || profile.steps > BOARD_CHIRP_MAX_STEPS)
    return "Scope sweep timing unavailable";
  uint32_t step = PLATFORM_APB_TIMER_HZ / profile.external_step_hz;
  board_chirp_timing_t timing = {
      .first_step_ticks = step, .step_period_ticks = step,
      .step_high_ticks = step / 2U, .step_count = (uint16_t)profile.steps,
      .end_ticks = interval_us * (PLATFORM_APB_TIMER_HZ / 1000000U),
      .reset_ticks = chirps > 1U ? step * (profile.steps + 1U) : 0U,
      .chirp_count = (uint16_t)chirps};

  if (!firmware_capture_reserve())
    return "RADAR busy";
  if (!board_timer_scope_prepare(&timing)) {
    firmware_capture_release();
    return "Scope timer unavailable";
  }
  temporary_rf = !firmware_status().radar_ready;
  if (temporary_rf) {
    board_rf_power_on_serviced(service_rail_startup);
    board_gain_init();
    if (!usb_console_connected()) {
      (void)disarm();
      firmware_capture_release();
      return "USB console disconnected during rail startup";
    }
  }
  if (!adf4158_program_ramp(&profile, &actual)) {
    (void)disarm();
    firmware_capture_release();
    return "Scope PLL programming failed";
  }
  /* The PLL interface is write-only. The marker certifies timer timing. */
  adf4158_start_ramp();
  period_us = interval_us;
  count = (uint16_t)chirps;
  sent = markers = 0U;
  stopping = motion_started = false;
  tx_progress_ms = time_ms();
  phase = HEADER;
  return NULL;
#endif
}

/* Never let USB writes delay or determine a hardware marker. All marker
 * observations fit in non-cacheable DMA memory for the whole train. */
static bool write_line(const char *line, int n, size_t capacity) {
  if (n <= 0 || (size_t)n >= capacity || time_expired(tx_progress_ms, TX_TIMEOUT_MS)) {
    release();
    return false;
  }
  if (!usb_console_write_bytes(line, (size_t)n))
    return false;
  tx_progress_ms = time_ms();
  return true;
}

void scope_sweep_poll(void) {
  if (phase == IDLE)
    return;
  if (!usb_console_connected()) {
    release();
    return;
  }
  char line[200];
  if (phase == HEADER) {
    /* newlib-nano printf supports 32-bit integers on the target. */
    uint64_t hz = board_adf4158_ramp.pll.frequency_hz;
    int n = snprintf(line, sizeof(line),
                     "# scope_sweep=1,chirps=%u,interval_us=%lu,start_hz=%lu%09lu,"
                     "step_hz=%lu,steps=%lu,step_rate_hz=%lu,"
                     "marker=last_step_fall,clock=tim5_us\r\n",
                     (unsigned)count, (unsigned long)period_us,
                     (unsigned long)(hz / 1000000000U), (unsigned long)(hz % 1000000000U),
                     (unsigned long)actual.step_hz, (unsigned long)board_adf4158_ramp.steps,
                     (unsigned long)board_adf4158_ramp.external_step_hz);
    if (!write_line(line, n, sizeof(line)))
      return;
    motion_started = motion_usb_begin(0U);
    if (!motion_started) {
      end_train("error");
      return;
    }
    /* Give both IMUs a pre-roll even if host backpressure delayed the header. */
    hw_start_ms = time_ms();
    phase = SETTLING;
    return;
  }
  if (phase != DRAIN) {
    if (!motion_usb_active() || board_timer_chirp_has_error()) {
      end_train("error");
    } else if (stopping) {
      end_train("stopped");
    } else if (phase == SETTLING && time_expired(hw_start_ms, BOARD_PLL_SETTLE_MS)) {
      hw_start_ms = time_ms();
      board_timer_chirp_start();
      phase = RUNNING;
    } else if (phase == RUNNING) {
      if (board_timer_chirp_complete())
        end_train(board_timer_scope_marker_count() == count ? "complete" : "error");
      else if (time_expired(hw_start_ms, (period_us * count) / 1000U + TRAIN_TIMEOUT_MARGIN_MS))
        end_train("error");
    }
    return;
  }
  if (sent < markers) {
    int n = snprintf(line, sizeof(line), "# scope_marker=%u,t_us=%lu\r\n",
                     (unsigned)sent + 1U,
                     (unsigned long)board_timer_scope_marker_us(sent));
    if (write_line(line, n, sizeof(line)))
      ++sent;
    return;
  }
  if (motion_started && motion_usb_active()) {
    /* The motion exporter enforces its own backpressure deadline. */
    tx_progress_ms = time_ms();
    return;
  }
  if (motion_started && !motion_usb_succeeded())
    result = "error";
  int n = snprintf(line, sizeof(line), "# scope_status=%s,markers=%u\r\n",
                   result, (unsigned)sent);
  if (write_line(line, n, sizeof(line)))
    release();
}
