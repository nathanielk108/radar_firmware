/* Host test: link src/drivers/bq25883.c and src/services/usb_charge.c using
 * the compiler/include flags in tests/usb_power_startup.c. Run once normally,
 * then with no-cc or no-i2c as argv[1]. */
#include "board/board_i2c.h"
#include "board/board_power.h"
#include "board/board_usb_cc.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/usb_charge.h"
#include "system/log.h"
#include <assert.h>
#include <string.h>

static uint8_t regs[0x26] = {[0x25] = 0x18}; /* PN=3 */
static uint32_t now, started, duration = 325;
static uint16_t cc1_mv = 1695;
static bool ce_high = true, qualified, cc_ok = true, bus_ok = true;
static bool mounted, suspended, uninterrupted;
static unsigned int loaded_scans, starts;
const i2c_config_t batt_i2c_config = {0};

uint32_t time_ms(void) { return now; }
void time_delay_ms(uint32_t ms) { now += ms; }
bool time_expired(uint32_t start, uint32_t ms) { return now - start >= ms; }
void board_i2c_batt_init(void) {}
void board_i2c_batt_reset(void) {}
bool board_battery_power_good(void) { return qualified; }
void board_battery_charge_inhibit(bool inhibit) {
  assert(!uninterrupted || !inhibit);
  ce_high = inhibit;
}
bool board_usb_cc_init(void) { return cc_ok; }
bool board_usb_cc_read_mv(uint16_t *a, uint16_t *b) {
  *a = cc1_mv;
  *b = 0;
  return cc_ok;
}
bool usb_configured_power_available(void) { return mounted && !suspended; }
void log_write(log_level_t level, const char *fmt, ...) {
  (void)level;
  (void)fmt;
}

i2c_status_t i2c_init(const i2c_config_t *cfg) {
  assert(cfg == &batt_i2c_config);
  return bus_ok ? I2C_STATUS_OK : I2C_STATUS_NACK;
}
i2c_status_t i2c_write(const i2c_config_t *cfg, uint8_t addr, const uint8_t *tx,
                       uint8_t count, uint32_t timeout) {
  (void)timeout;
  assert(bus_ok && cfg == &batt_i2c_config && addr == 0x6b && count == 2);
  assert(tx[0] < sizeof(regs));
  regs[tx[0]] = tx[1];
  if (tx[0] == 0x15 && (tx[1] & 0x80)) {
    assert(tx[1] == 0xe0); /* one-shot, ADC_SAMPLE=10 */
    ++starts;
    if (regs[0x02] & 0x40)
      ++loaded_scans;
    started = now;
  }
  return I2C_STATUS_OK;
}
i2c_status_t i2c_write_read(const i2c_config_t *cfg, uint8_t addr,
                            const uint8_t *tx, uint8_t tx_count, uint8_t *rx,
                            uint8_t rx_count, uint32_t timeout) {
  (void)timeout;
  assert(bus_ok && cfg == &batt_i2c_config && addr == 0x6b && tx_count == 1);
  assert(tx[0] + rx_count <= sizeof(regs));
  if (now - started >= duration)
    regs[0x15] &= 0x7f;
  regs[0x0c] = qualified ? 0x80 : 0;
  memcpy(rx, &regs[tx[0]], rx_count);
  return I2C_STATUS_OK;
}

static void run_for(unsigned ms) {
  for (unsigned elapsed = 0; elapsed < ms; elapsed += 5) {
    now += 5;
    usb_charge_task();
  }
}

static void driver_timing(void) {
  now = UINT32_MAX - 150U; /* One scan straddles timer rollover. */
  bq25883_snapshot_t sample;
  bool complete = true;
  assert(bq25883_adc_start() == BQ25883_OK);
  now += 275;
  assert(bq25883_adc_poll(&sample, &complete) == BQ25883_OK && !complete);
  now += 50;
  assert(bq25883_adc_poll(&sample, &complete) == BQ25883_OK && complete);
  assert(bq25883_adc_poll(&sample, &complete) == BQ25883_ERROR_ADC && !complete);
  assert(bq25883_adc_start() == BQ25883_OK);
  now += 800;
  assert(bq25883_adc_poll(&sample, &complete) == BQ25883_ERROR_ADC_TIMEOUT &&
         !complete);
  assert(bq25883_adc_start() == BQ25883_OK);
  regs[0x15] = 0x30; /* Charger reset before our conversion completed. */
  assert(bq25883_adc_poll(&sample, &complete) == BQ25883_ERROR_ADC && !complete);
  now = starts = 0;
}

int main(int argc, char **argv) {
  cc_ok = argc == 1 || strcmp(argv[1], "no-cc") != 0;
  bus_ok = argc == 1 || strcmp(argv[1], "no-i2c") != 0;
  if (bus_ok)
    driver_timing();
  duration = 85;
  regs[0x1b] = 0x13; regs[0x1c] = 0xef; /* VBUS=5103 mV */
  regs[0x1d] = 0x1f; regs[0x1e] = 0x2f; /* VBAT=7983 mV */
  regs[0x21] = 2; /* TS=50% */
  usb_charge_init();
  usb_charge_qualify_startup_source();
  assert(now == 0 && ce_high && !usb_charge_connector_present());
  run_for(350);
  usb_charge_status_t status = usb_charge_status();
  assert(status.ready == bus_ok);
  assert(status.cc_valid == cc_ok && status.cc1_mv == (cc_ok ? cc1_mv : 0));
  assert(status.advertised_ma == (cc_ok ? 3000 : 0));
  assert(usb_charge_connector_present() == bus_ok && !loaded_scans && ce_high);
  if (!bus_ok)
    return 0;

  bq25883_snapshot_t sample;
  uint32_t age;
  assert(usb_charge_get_snapshot(&sample, &age) && sample.vbus_mv == 5103 &&
         !sample.power_good && age >= duration);
  if (!cc_ok) {
    regs[0x1b] = regs[0x1c] = 0;
    run_for(300);
    assert(!usb_charge_connector_present() && ce_high);
    regs[0x1b] = 0x13; regs[0x1c] = 0xef;
    qualified = true;
    run_for(400);
    assert(ce_high);
    mounted = true;
    run_for(1200);
    assert(ce_high == (USB_CHARGE_MAX_INPUT_MA != 500U));
    suspended = true;
    run_for(5);
    assert(ce_high);
    return 0;
  }
  qualified = true;
  run_for(400);
  assert(loaded_scans && !ce_high);
  assert(usb_charge_status().input_limit_ma == USB_CHARGE_MAX_INPUT_MA);
  assert(regs[0x03] == (USB_CHARGE_MAX_INPUT_MA - 500U) / 100U);
  qualified = false;
  run_for(5);
  assert(ce_high && usb_charge_connector_present());
  unsigned probes = loaded_scans;
  run_for(350);
  assert(loaded_scans == probes && ce_high && usb_charge_connector_present());
  cc1_mv = 0;
  run_for(5);
  assert(!usb_charge_connector_present() && !usb_charge_get_snapshot(&sample, &age));
  cc1_mv = 1695;
  run_for(5);
  assert(!usb_charge_connector_present()); /* New plug cannot reuse old VBUS. */
  run_for(350);
  assert(usb_charge_connector_present() && ce_high);

  qualified = true;
  run_for(400);
  assert(!ce_high);

  unsigned first_scan = starts;
  duration = 325;
  uninterrupted = true;
  bool age_includes_scan = false;
  for (unsigned elapsed = 0; elapsed < 1800; elapsed += 5) {
    run_for(5);
    assert(!ce_high && usb_charge_get_snapshot(&sample, &age));
    age_includes_scan |= age > 500;
  }
  uninterrupted = false;
  assert(starts >= first_scan + 5 && age_includes_scan);
  uint32_t charge_cycles = usb_charge_status().charge_starts;
  now += 510; /* No foreground polling. Old permission expires on resumption. */
  usb_charge_task();
  assert(ce_high && !usb_charge_get_snapshot(&sample, &age));
  duration = 85;
  run_for(1450);
  assert(!ce_high && usb_charge_status().charge_starts == charge_cycles + 1);

  mounted = true;
  cc1_mv = 430; /* Default-current source with an enumerated USB device. */
  run_for(5);
  assert(!ce_high && usb_charge_status().advertised_ma == 500U);
  assert(usb_charge_status().input_limit_ma == 500U && regs[0x03] == 0);

  cc1_mv = 930; /* Require a stable 1.5 A advertisement before increasing. */
  run_for(15);
  assert(usb_charge_status().input_limit_ma == 500U && regs[0x03] == 0);
  run_for(5);
  const uint16_t expected_ma =
      USB_CHARGE_MAX_INPUT_MA < 1500U ? USB_CHARGE_MAX_INPUT_MA : 1500U;
  assert(!ce_high && usb_charge_status().advertised_ma == 1500U);
  assert(usb_charge_status().input_limit_ma == expected_ma);
  assert(regs[0x03] == (expected_ma - 500U) / 100U);

  cc1_mv = 650; /* In the gap between default and 1.5 A advertisements. */
  run_for(25);
  assert(ce_high == (USB_CHARGE_MAX_INPUT_MA != 500U));
  assert(usb_charge_status().input_limit_ma == 500 && regs[0x03] == 0);
  suspended = true;
  run_for(5);
  assert(ce_high);
  mounted = false;
  suspended = false;
  run_for(1200);
  assert(ce_high);
  cc1_mv = 1695;
  run_for(1400);
  assert(!ce_high);

  /* A converter reset during an approved cycle revokes it even with recent
   * previous telemetry. An ordinary scan cannot authorize a restart. */
  unsigned before_restart = starts;
  while (starts == before_restart)
    run_for(5);
  regs[0x15] = 0x30;
  run_for(25);
  assert(ce_high);
  run_for(1450);
  assert(!ce_high);
  duration = 800; /* A hung conversion must revoke charging permission. */
  run_for(450);
  if (!ce_high) /* There may have been a short idle interval before trigger. */
    run_for(125);
  assert(ce_high && usb_charge_status().adc_timeouts > 0);
  run_for(525);
  assert(!usb_charge_get_snapshot(&sample, &age));
  return 0;
}
