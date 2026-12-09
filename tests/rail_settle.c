/* Native rail sequencing regression. Build with the STM32 include paths in
 * tests/pll_cw.c. Simulate the GPIO enable readbacks and wrap the MCU clock. */
#include "board/board_gpio.h"
#include "board/board_pins.h"
#include <assert.h>

static bool five, fifteen;
static uint32_t now, five_at, fifteen_at, service_calls, max_delay;

static bool *enable_pin(GPIO_TypeDef *port, uint32_t bit) {
  if (port == RF_5V_EN_PORT && bit == (1UL << RF_5V_EN_PIN))
    return &five;
  assert(port == RF_15V_EN_PORT && bit == (1UL << RF_15V_EN_PIN));
  return &fifteen;
}
static void set_enable(GPIO_TypeDef *port, uint32_t bit) {
  bool *rail = enable_pin(port, bit);
  if (!*rail) {
    if (rail == &five) five_at = now;
    else fifteen_at = now;
    *rail = true;
  }
}

#define LL_GPIO_SetOutputPin(port, bit) set_enable(port, bit)
#define LL_GPIO_ResetOutputPin(port, bit) (*enable_pin(port, bit) = false)
#define LL_GPIO_IsOutputPinSet(port, bit) (*enable_pin(port, bit))
#include "../src/board/board_power.c"

uint32_t time_ms(void) { return now; }
uint32_t time_elapsed_ms(uint32_t start) { return now - start; }
bool time_expired(uint32_t start, uint32_t duration) { return now - start >= duration; }
void time_delay_ms(uint32_t duration) {
  if (duration > max_delay) max_delay = duration;
  now += duration;
}
static void service(void) {
  assert(five);
  ++service_calls;
}

int main(void) {
  now = UINT32_MAX - 10U;
  board_rf_power_on_serviced(service);
  assert(five && fifteen && fifteen_at - five_at == 200U && now - fifteen_at == 200U);
  assert(service_calls == 400U && max_delay == 1U);
  board_lcd_power_enable(true);
  board_rf_power_off();
  assert(five && !fifteen);
  service_calls = max_delay = 0;
  board_rf_power_on_serviced(service);
  assert(five && fifteen && service_calls == 200U && max_delay == 1U);
  board_aux_power_enable(true, true);
  board_rf_power_off();
  assert(five && fifteen);
  board_aux_power_enable(false, false);
  board_lcd_power_enable(false);
  assert(!five && !fifteen);
  service_calls = max_delay = 0;
  board_rf_power_on();
  assert(five && fifteen && now - five_at == 400U && max_delay == 200U && !service_calls);
  return 0;
}
