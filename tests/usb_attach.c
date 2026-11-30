/* Native USB supply, attach, detach, and reconnect regression:
 * d=vendor/STM32CubeH7/Drivers/CMSIS
 * cc -std=gnu11 -O2 -DSTM32H743xx -Iinclude -isystem $d/Include \
 *   -isystem $d/Device/ST/STM32H7xx/Include -isystem vendor/tinyusb/src \
 *   tests/usb_attach.c -o build/usb_attach && ./build/usb_attach
 */
#include "stm32h7xx.h"
#include "tusb.h"
#include <assert.h>

static PWR_TypeDef power;
static RCC_TypeDef clocks;
static unsigned pin_setups, priority, clears, starts, stops, polls;
static bool port_ready, accept_start, open_port;
#undef RCC
#undef PWR
#undef NVIC_SetPriority
#undef NVIC_ClearPendingIRQ
#define RCC (&clocks)
#define PWR (&power)
#define NVIC_SetPriority(irq, pri) (assert((irq) == OTG_FS_IRQn), priority = (pri))
#define NVIC_ClearPendingIRQ(irq) (assert((irq) == OTG_FS_IRQn), ++clears)
#include "../src/platform/usb.c"

void board_usb_init(void) { ++pin_setups; }
uint32_t time_ms(void) { return 0; }
bool tusb_rhport_init(uint8_t port, const tusb_rhport_init_t *init) {
  assert(port == 0 && !port_ready && init->role == TUSB_ROLE_DEVICE &&
         init->speed == TUSB_SPEED_FULL);
  ++starts;
  port_ready = accept_start;
  return port_ready;
}
bool tusb_deinit(uint8_t port) {
  assert(port == 0);
  ++stops;
  port_ready = open_port = false;
  return true;
}
void tusb_int_handler(uint8_t port, bool in_isr) { (void)port; (void)in_isr; }
bool tud_inited(void) { return port_ready; }
bool tud_mounted(void) { return port_ready; }
bool tud_suspended(void) { return false; }
void tud_task_ext(uint32_t timeout, bool in_isr) {
  (void)timeout;
  assert(port_ready && !in_isr);
  ++polls;
}
bool tud_cdc_n_connected(uint8_t interface) { assert(interface == 0); return open_port; }
uint32_t tud_cdc_n_read(uint8_t interface, void *data, uint32_t n) {
  (void)interface; (void)data; (void)n;
  return 0;
}
uint32_t tud_cdc_n_write_available(uint8_t interface) { (void)interface; return 64; }
uint32_t tud_cdc_n_write(uint8_t interface, const void *data, uint32_t n) {
  (void)interface; (void)data;
  return n;
}
uint32_t tud_cdc_n_write_flush(uint8_t interface) { (void)interface; return 0; }

int main(void) {
  assert(!usb_init());
  assert((power.CR3 & PWR_CR3_USB33DEN) && !pin_setups && !starts);
  assert(!usb_init() && !pin_setups);
  power.CR3 |= PWR_CR3_USB33RDY;
  assert(usb_init() && pin_setups == 1 && priority == 5);
  assert((clocks.D2CCIP2R & RCC_D2CCIP2R_USBSEL_Msk) == RCC_D2CCIP2R_USBSEL_0);
  assert(clocks.AHB1ENR & RCC_AHB1ENR_USB2OTGFSEN);
  usb_task(false);
  assert(!starts && !stops);
  usb_task(true); /* TinyUSB failed to start once. */
  assert(!port_ready && !polls && starts == 1);
  accept_start = true;
  usb_task(true);
  assert(port_ready && starts == 2 && clears == starts && polls == 1);
  assert(!usb_console_connected() && usb_configured_power_available());
  open_port = true;
  usb_task(true);
  assert(usb_console_connected() && polls == 2 && starts == 2);
  usb_task(false);
  assert(!usb_console_connected() && !usb_configured_power_available());
  unsigned prior_stops = stops;
  usb_task(false);
  assert(stops == prior_stops);
  usb_task(true);
  assert(starts == 3 && polls == 3 && port_ready && !open_port);
  return 0;
}
