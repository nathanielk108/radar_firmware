/* USB input negotiation before the first RF load. Run on Linux:
 * d=vendor/STM32CubeH7/Drivers
 * cc -std=c11 -Wall -Wextra -Werror -DSTM32H743xx -Iinclude \
 *    -isystem $d/CMSIS/Include -isystem $d/CMSIS/Device/ST/STM32H7xx/Include \
 *    tests/usb_power_startup.c src/services/usb_charge.c -o /tmp/usb-start
 * for s in battery no-charger no-adc default 1500 3000 ambiguous changing detach write-error; do
 *   /tmp/usb-start "$s" || exit 1
 * done
 */
#include <assert.h>
#include <string.h>
#include "board/board_i2c.h"
#include "board/board_power.h"
#include "board/board_usb_cc.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/usb_charge.h"
#include "system/log.h"

static const char *scenario;
static uint32_t now;
static uint16_t verified_limit;
static unsigned battery_probes;
const i2c_config_t batt_i2c_config = {0};

static bool is(const char *name) { return strcmp(scenario, name) == 0; }

uint32_t time_ms(void) { return now; }
void time_delay_ms(uint32_t ms) { now += ms; }
bool time_expired(uint32_t start, uint32_t ms) { return now - start >= ms; }
void log_write(log_level_t level, const char *fmt, ...) { (void)level; (void)fmt; }
void board_i2c_batt_init(void) {}
void board_i2c_batt_reset(void) {}
i2c_status_t i2c_init(const i2c_config_t *config) {
  assert(config == &batt_i2c_config);
  return I2C_STATUS_OK;
}
bool board_battery_power_good(void) {
  return !is("battery") && !(is("detach") && now >= 50U);
}
bool board_usb_cc_init(void) { return !is("no-adc"); }
bool board_usb_cc_read_mv(uint16_t *cc1, uint16_t *cc2) {
  *cc1 = (is("3000") || is("write-error") || is("detach")) ? 1600U : 930U;
  *cc2 = is("ambiguous") ? 930U : 0U;
  if (is("default") || (is("changing") && now >= 50U))
    *cc1 = 430U;
  return true;
}
void board_battery_charge_inhibit(bool inhibit) { assert(inhibit); }
bool usb_configured_power_available(void) { return false; }
bq25883_status_t bq25883_init(void) {
  verified_limit = USB_CONFIGURED_CURRENT_MA;
  return is("no-charger") ? BQ25883_ERROR_NACK : BQ25883_OK;
}
const char *bq25883_status_name(bq25883_status_t err) { (void)err; return "test"; }
bq25883_status_t bq25883_set_input_current_limit_ma(uint16_t ma) {
  (void)ma;
  assert(0 && "charging must be inhibited during startup");
  return BQ25883_ERROR_RANGE;
}
bq25883_status_t bq25883_apply_usb_current(uint16_t ma, bool charge) {
  assert(!charge && now >= 100U && !battery_probes);
  if (is("write-error"))
    return BQ25883_ERROR_VERIFY;
  verified_limit = ma;
  return BQ25883_OK;
}
bq25883_status_t bq25883_set_battery_discharge(bool on) {
  if (on)
    ++battery_probes;
  return BQ25883_OK;
}
bq25883_status_t bq25883_adc_start(void) { return BQ25883_OK; }
bq25883_status_t bq25883_adc_poll(bq25883_snapshot_t *s, bool *complete) {
  (void)s;
  *complete = false;
  return BQ25883_OK;
}

int main(int argc, char **argv) {
  assert(argc == 2);
  scenario = argv[1];
  usb_charge_init();
  usb_charge_qualify_startup_source();
  usb_charge_status_t status = usb_charge_status();
  uint16_t advertised = is("1500") ? 1500U : is("3000") ? 3000U : 500U;
  uint16_t expected = advertised < USB_CHARGE_MAX_INPUT_MA
                          ? advertised : USB_CHARGE_MAX_INPUT_MA;
  assert(verified_limit == expected && status.input_limit_ma == expected);
  assert(status.update_failed ==
         (USB_CHARGE_MAX_INPUT_MA > 500U && is("write-error")));
  assert(!battery_probes && now <= 110U);
  if (is("battery") || is("no-charger") || is("no-adc"))
    assert(now == 0U);
  if (is("1500") || is("3000") || is("default")) {
    assert(status.advertised_ma == advertised && now >= 100U);
    time_delay_ms(5U);
    usb_charge_task();
    assert(battery_probes == 1U);
  }
  return 0;
}
