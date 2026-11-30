#pragma once

#include "services/waveform.h"
#include <stdbool.h>
#include <stdint.h>

#define FIRMWARE_GAIN_MIN_MV 200U
#define FIRMWARE_GAIN_MAX_MV 3100U
#define FIRMWARE_WAVEFORM_CW_HZ 5800000000ULL

typedef struct {
  bool usb_ready;
  bool vbus_present;
  bool charger_power_good;
  bool charge_inhibited;
  bool efuse_power_good;
  bool radar_ready;
  bool rail_5v_enabled;
  bool rail_15v_enabled;
} firmware_status_t;

typedef enum {
  FIRMWARE_RAILS_OFF,
  FIRMWARE_RAILS_5V,
  FIRMWARE_RAILS_ALL
} firmware_rail_mode_t;

bool firmware_init(void);
/* Foreground motion and housekeeping. Charger I/O can wait for its bus,
 * so service deadline-sensitive ADC blocks before calling this function. */
void firmware_poll(void);
firmware_status_t firmware_status(void);

/* One foreground capture session may reserve RF settings across inter-burst
 * gaps and output writes. Release after cancelling or finishing acquisition. */
bool firmware_capture_reserve(void);
void firmware_capture_release(void);

/* Foreground only. RF power and gain changes require idle acquisition. */
bool firmware_rf_enable(bool enable);

/* Foreground only. Configure saves a validated profile in RAM while stopped.
 * Start applies it when RF is ready and acquisition is idle. Both return NULL
 * on success or a static error message. Stop releases the PLL for capture. */
const char *firmware_waveform_configure(const waveform_config_t *config,
                                        waveform_result_t *result);
const char *firmware_waveform_start(void);
/* True when a profile has been saved. Both output pointers are optional. */
bool firmware_waveform_status(waveform_config_t *config,
                              waveform_result_t *result);
/* Includes the settling interval before a ramp or symbol train begins. */
bool firmware_waveform_active(void);
void firmware_waveform_stop(void);
/* Manually sequence regulator enables without probing the RF board. */
bool firmware_rails_set(firmware_rail_mode_t mode);
bool firmware_gain_set(uint16_t millivolts);
bool firmware_gain_get(uint16_t *millivolts);
