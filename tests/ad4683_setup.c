/* Run from the repository root:
 * cube=vendor/STM32CubeH7/Drivers
 * cc -std=c11 -DSTM32H743xx -Iinclude -isystem $cube/CMSIS/Include \
 *    -isystem $cube/CMSIS/Device/ST/STM32H7xx/Include \
 *    src/drivers/ad4683.c tests/ad4683_setup.c -o /tmp/ad4683_setup
 * /tmp/ad4683_setup
 */
#include "board/board_pins.h"
#include "board/board_spi.h"
#include "drivers/ad4683.h"
#include <assert.h>
#include <stddef.h>

const spi_config_t adc_master_spi_config = {0}, adc_slave_spi_config = {0};
static uint16_t registers[4], pending_read;
static bool lose_config_write, fail_alert_read;
static bool persistent_setup_fault, fail_hard_reset;
static unsigned int hard_resets;

void time_delay_us(uint32_t delay) { assert(delay >= 2U); }

spi_status_t spi_transfer_pair(const spi_config_t *master, const spi_config_t *slave,
                               uint16_t tx, uint16_t *a, uint16_t *b,
                               GPIO_TypeDef *port, uint8_t pin, uint32_t timeout) {
  assert(master == &adc_master_spi_config && slave == &adc_slave_spi_config);
  assert(port == ADC_A_CS_PORT && pin == ADC_A_CS_PIN && timeout > 0U);
  uint16_t address = (tx >> 12) & 7U;
  assert(address < 4U);
  if (pending_read == 3U && fail_alert_read)
    return SPI_STATUS_TIMEOUT;
  *a = pending_read ? registers[pending_read] : 0x1234U;
  *b = 0xFFFFU;
  pending_read = 0U;
  if (tx & 0x8000U) {
    assert(address == 1U || address == 2U);
    if (address == 2U && (tx & 0xFFU)) {
      assert(tx == 0xA0FFU);
      ++hard_resets;
      if (fail_hard_reset)
        return SPI_STATUS_TIMEOUT;
      registers[1] = 0U;
      registers[2] = 0U;
      registers[3] = persistent_setup_fault ? 0x0100U : 0U;
      return SPI_STATUS_OK;
    }
    registers[address] = lose_config_write ? 0U : tx & 0x0FFFU;
  } else {
    pending_read = address;
  }
  return SPI_STATUS_OK;
}

int main(void) {
  assert(ad4683_init() == AD4683_OK);
  assert(registers[1] == 2U && registers[2] == 0U);
  assert(hard_resets == 0U);
  uint16_t a, b;
  assert(ad4683_transfer(0x1000U, &a, &b) == AD4683_OK);
  ad4683_sample_t sample;
  assert(ad4683_read_sample(&sample) == AD4683_OK);
  assert(sample.a == 0x1234 && sample.b == -1);
  registers[3] = 0x0020U; /* An input threshold alert is independent. */
  assert(ad4683_init() == AD4683_OK && hard_resets == 0U);
  registers[3] = 0x0120U;
  assert(ad4683_init() == AD4683_OK);
  assert(hard_resets == 1U && registers[1] == 2U && registers[2] == 0U);
  registers[3] = 0x0100U;
  persistent_setup_fault = true;
  assert(ad4683_init() == AD4683_ERROR_SETUP && hard_resets == 2U);
  fail_hard_reset = true;
  assert(ad4683_init() == AD4683_ERROR_TIMEOUT && hard_resets == 3U);
  registers[3] = 0U;
  lose_config_write = true;
  assert(ad4683_init() == AD4683_ERROR_CONFIG);
  lose_config_write = false;
  fail_alert_read = true;
  assert(ad4683_init() == AD4683_ERROR_TIMEOUT);
  assert(hard_resets == 3U);
  return 0;
}
