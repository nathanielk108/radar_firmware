/* Native register model. Link with src/platform/i2c.c, the CMSIS include
 * flags in tests/usb_power_startup.c, and STM32H7xx_HAL_Driver/Inc. */
#include "platform/i2c.h"
#include "platform/time.h"
#include <assert.h>

static I2C_TypeDef bus;
static const i2c_config_t config = {.i2c = &bus};
static uint64_t ticks;
static unsigned calls;

uint32_t time_ms(void) { return (uint32_t)(ticks / 1000U); }
uint32_t time_us(void) { return (uint32_t)ticks; }
uint32_t time_elapsed_ms(uint32_t start) {
  ticks += 10U;
  return time_ms() - start;
}

static void advance_transfer(void) {
  switch (++calls) {
  case 1: bus.ISR = 0; break; /* Wait for the previous bus owner. */
  case 2: bus.ISR = I2C_ISR_TXIS; break;
  case 3: bus.ISR = I2C_ISR_TC; break;
  case 4:
    assert(bus.CR2 & I2C_CR2_RD_WRN);
    bus.RXDR = 0x42;
    bus.ISR = I2C_ISR_RXNE;
    break;
  case 5: bus.ISR = I2C_ISR_STOPF; break;
  default: assert(0 && "unexpected service slot");
  }
}

static void exceed_deadline(void) {
  ++calls;
  ticks += 3000U;
  bus.ISR = I2C_ISR_TXIS | I2C_ISR_STOPF;
}

int main(void) {
  uint8_t reg = 0x19, value = 0;
  bus.CR1 = I2C_CR1_PE;
  bus.ISR = I2C_ISR_BUSY;
  ticks = UINT32_MAX - 150U; /* The service interval crosses TIM5 rollover. */
  i2c_set_wait_service(advance_transfer);
  assert(i2c_write_read(&config, 0x6b, &reg, 1, &value, 1, 20) == I2C_STATUS_OK);
  assert(calls == 5 && value == 0x42 && bus.TXDR == reg);

  i2c_set_wait_service(NULL);
  bus.ISR = I2C_ISR_BUSY;
  assert(i2c_write(&config, 0x6b, &reg, 1, 2) == I2C_STATUS_TIMEOUT);
  assert(calls == 5);

  i2c_set_wait_service(exceed_deadline);
  bus.ISR = 0;
  assert(i2c_write(&config, 0x6b, &reg, 1, 2) == I2C_STATUS_TIMEOUT);
  assert(calls == 6);
  bus.ISR = I2C_ISR_NACKF;
  assert(i2c_read(&config, 0x6b, &value, 1, 10) == I2C_STATUS_NACK);
  assert(calls == 6);
  return 0;
}
