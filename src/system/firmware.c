#include "system/firmware.h"

#include "../services/waveform_internal.h"
#include "app/motion_usb.h"
#include "board/board_display.h"
#include "board/board_freq.h"
#include "board/board_gain.h"
#include "board/board_power.h"
#include "board/board_spi.h"
#include "drivers/ad4683.h"
#include "drivers/adf4158.h"
#include "platform/clock.h"
#include "platform/core.h"
#include "platform/debug_swo.h"
#include "platform/i2c.h"
#include "platform/mpu.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/acquisition.h"
#include "services/chirp.h"
#include "services/display.h"
#include "services/motion.h"
#include "services/storage.h"
#include "services/usb_charge.h"
#include "system/log.h"

static bool radar_ready;
static bool usb_ready;
static bool capture_reserved;

_Static_assert(FIRMWARE_GAIN_MIN_MV == BOARD_GAIN_MIN_MV &&
                   FIRMWARE_GAIN_MAX_MV == BOARD_GAIN_MAX_MV,
               "Public gain limits must match board limits");

static bool capture_active(void) {
  return capture_reserved || chirp_pll_owned() || acquisition_active();
}

bool firmware_capture_reserve(void) {
  if (capture_active() || firmware_waveform_active())
    return false;
  capture_reserved = true;
  return true;
}

void firmware_capture_release(void) { capture_reserved = false; }

static bool init_mcu(void) {
  core_enable_faults();
  core_enable_cycle_counter();
  clock_status_t status = clock_init();
  debug_swo_init();
  if (status != CLOCK_OK) {
    debug_swo_write("Clock init failed: ");
    debug_swo_hex32((uint32_t)status);
    debug_swo_write("\r\n");
    return false;
  }
  mpu_init();
  core_enable_icache();
  core_enable_dcache();
  if (!time_init()) {
    debug_swo_write("Timebase init failed\r\n");
    return false;
  }
  return true;
}

static bool init_acquisition(void) {
  if (spi_init(&adc_slave_spi_config) != SPI_STATUS_OK ||
      spi_init(&adc_master_spi_config) != SPI_STATUS_OK) {
    LOG_ERROR("AD4683: SPI init failed");
    return false;
  }
  ad4683_status_t adc = ad4683_init();
  if (adc != AD4683_OK) {
    LOG_ERROR("AD4683: %s", ad4683_status_name(adc));
    return false;
  }
  acquisition_status_t status = acquisition_init();
  if (status != ACQUISITION_OK) {
    LOG_ERROR("AD4683 DMA: %s", acquisition_status_name(status));
    return false;
  }
  return true;
}

bool firmware_rf_enable(bool enable) {
  if (capture_active())
    return false;
  if (enable == radar_ready)
    return true;
  if (enable) {
    board_rf_power_on();
    adf4158_power_down();
    if (init_acquisition()) {
      board_gain_init();
      radar_ready = true;
      LOG_INFO("RADAR ADC ready; PLL in software power-down");
      return true;
    }
  } else {
    (void)acquisition_deinit();
    if (firmware_waveform_active())
      firmware_waveform_stop();
    else
      adf4158_power_down();
    board_gain_disable();
  }
  board_rf_power_off();
  radar_ready = false;
  LOG_INFO("RF stopped; 5v_en=%u 15v_en=%u",
           (unsigned)board_power_5v_enabled(), (unsigned)board_power_15v_enabled());
  return !enable;
}

bool firmware_waveform_active(void) { return waveform_owns_pll(); }

bool firmware_waveform_status(waveform_config_t *config,
                              waveform_result_t *result) {
  return waveform_status(config, result);
}

const char *firmware_waveform_configure(const waveform_config_t *config,
                                        waveform_result_t *result) {
  return waveform_configure(config, result);
}

const char *firmware_waveform_start(void) {
  if (capture_active())
    return "RADAR busy";
  if (!radar_ready)
    return "RF is off or unavailable";
  return waveform_start();
}

void firmware_waveform_stop(void) { waveform_stop(); }

bool firmware_rails_set(firmware_rail_mode_t mode) {
  if ((unsigned)mode > FIRMWARE_RAILS_ALL || capture_active())
    return false;
  if (mode == FIRMWARE_RAILS_OFF)
    (void)display_enable(false);
  if (mode != FIRMWARE_RAILS_ALL)
    (void)firmware_rf_enable(false);
  board_aux_power_enable(mode != FIRMWARE_RAILS_OFF, mode == FIRMWARE_RAILS_ALL);
  return true;
}

bool firmware_gain_get(uint16_t *millivolts) {
  if (!radar_ready || !millivolts)
    return false;
  *millivolts = board_gain_get_mv();
  return true;
}

bool firmware_gain_set(uint16_t millivolts) {
  return radar_ready && !capture_active() && board_gain_set_mv(millivolts);
}

bool firmware_init(void) {
  board_power_init();
  board_freq_scope_trigger_low();
  board_display_init();
  if (!init_mcu())
    return false;

  LOG_INFO("RADAR boot; send help over USB CDC");
  usb_charge_init();
  usb_ready = usb_init();

  storage_init();
  if (storage_present()) {
    storage_status_t status = storage_mount();
    LOG_INFO("SD mount: %s", storage_status_name(status));
  }

  board_freq_init();
  board_spi_adc_init();
  usb_charge_qualify_startup_source();
  (void)firmware_rf_enable(true);
  /* Start the IMU streams after the blocking SD and rail setup. */
  motion_init();
  return true;
}

void firmware_poll(void) {
  motion_poll();
  /* Long BQ25883 reads span multiple data-ready edges. SPI motion polling
   * does not access I2C and leaves the DRDY interrupts enabled. */
  i2c_set_wait_service(motion_usb_active() ? motion_poll : NULL);
  debug_swo_poll();
  if (!usb_ready)
    usb_ready = usb_init();
  if (usb_ready)
    usb_task(usb_charge_connector_present());
  const char *error = waveform_poll();
  if (error)
    LOG_ERROR("%s", error);
  usb_charge_task();
  storage_poll();
}

firmware_status_t firmware_status(void) {
  return (firmware_status_t){.usb_ready = usb_ready,
                             .vbus_present = usb_charge_connector_present(),
                             .charger_power_good = board_battery_power_good(),
                             .charge_inhibited = board_battery_charge_inhibited(),
                             .efuse_power_good = board_efuse_power_good(),
                             .radar_ready = radar_ready,
                             .rail_5v_enabled = board_power_5v_enabled(),
                             .rail_15v_enabled = board_power_15v_enabled()};
}
