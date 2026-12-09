#include "platform/i2c.h"
#include "platform/time.h"
#include "stm32h7xx_ll_bus.h"
#include "stm32h7xx_ll_i2c.h"
#include <stdbool.h>

static void (*wait_service)(void);
static uint32_t last_service_us;

void i2c_set_wait_service(void (*service)(void)) { wait_service = service; }

static bool wait_expired(uint32_t start, uint32_t timeout_ms) {
  if (time_elapsed_ms(start) >= timeout_ms)
    return true;
  /* One slot per 100 us is about one byte on the 100 kHz charger bus.
   * Use the same original transaction deadline across every service slot. */
  if (wait_service && time_us() - last_service_us >= 100U) {
    wait_service();
    last_service_us = time_us();
    return time_elapsed_ms(start) >= timeout_ms;
  }
  return false;
}

static bool i2c_enable_clock(I2C_TypeDef *i2c) {
  if (i2c == I2C1)
    LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_I2C1);
  else if (i2c == I2C2)
    LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_I2C2);
  else if (i2c == I2C3)
    LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_I2C3);
  else if (i2c == I2C4)
    LL_APB4_GRP1_EnableClock(LL_APB4_GRP1_PERIPH_I2C4);
  else
    return false;
  return true;
}

static void i2c_clear_flags(I2C_TypeDef *i2c) {
  i2c->ICR = I2C_ICR_STOPCF | I2C_ICR_NACKCF | I2C_ICR_BERRCF | I2C_ICR_ARLOCF |
             I2C_ICR_OVRCF;
}

static i2c_status_t i2c_error(I2C_TypeDef *i2c) {
  uint32_t flags = i2c->ISR;
  if (flags & I2C_ISR_NACKF)
    return I2C_STATUS_NACK;
  if (flags & I2C_ISR_BERR)
    return I2C_STATUS_BUS_ERROR;
  if (flags & I2C_ISR_ARLO)
    return I2C_STATUS_ARBITRATION_LOST;
  if (flags & I2C_ISR_OVR)
    return I2C_STATUS_OVERRUN;
  return I2C_STATUS_OK;
}

/* Ensure a failed transaction does not leave the controller active.
   A slave physically holding SDA low still needs hardware-level recovery. */
static void i2c_abort(I2C_TypeDef *i2c) {
  if ((i2c->ISR & I2C_ISR_BUSY) != 0U) {
    i2c->CR2 |= I2C_CR2_STOP;
    uint32_t start = time_ms();
    while (((i2c->ISR & I2C_ISR_STOPF) == 0U) && !wait_expired(start, 2U)) {
    }
  }
  LL_I2C_Disable(i2c);
  i2c_clear_flags(i2c);
  i2c->CR2 = 0U;
  LL_I2C_Enable(i2c);
}

static i2c_status_t i2c_wait(I2C_TypeDef *i2c, uint32_t flag, uint32_t start,
                             uint32_t timeout_ms) {
  for (;;) {
    i2c_status_t error = i2c_error(i2c);
    if (error != I2C_STATUS_OK)
      return error;
    if ((i2c->ISR & flag) != 0U)
      return I2C_STATUS_OK;
    if (wait_expired(start, timeout_ms))
      return I2C_STATUS_TIMEOUT;
  }
}

static i2c_status_t i2c_begin(const i2c_config_t *config, uint8_t address,
                              uint32_t start, uint32_t timeout_ms) {
  if ((config == NULL) || (config->i2c == NULL) || (address > 0x7FU) ||
      (timeout_ms == 0U))
    return I2C_STATUS_INVALID_ARGUMENT;

  I2C_TypeDef *i2c = config->i2c;
  if ((i2c->CR1 & I2C_CR1_PE) == 0U)
    return I2C_STATUS_INVALID_ARGUMENT;
  while ((i2c->ISR & I2C_ISR_BUSY) != 0U) {
    if (wait_expired(start, timeout_ms))
      return I2C_STATUS_TIMEOUT;
  }
  i2c_clear_flags(i2c);
  return I2C_STATUS_OK;
}

i2c_status_t i2c_init(const i2c_config_t *config) {
  if ((config == NULL) || (config->i2c == NULL) ||
      !i2c_enable_clock(config->i2c))
    return I2C_STATUS_INVALID_ARGUMENT;

  I2C_TypeDef *i2c = config->i2c;
  LL_I2C_Disable(i2c);
  i2c->CR1 = 0U;
  i2c->CR2 = 0U;
  LL_I2C_SetTiming(i2c, config->timing);
  i2c_clear_flags(i2c);
  LL_I2C_Enable(i2c);
  return I2C_STATUS_OK;
}

i2c_status_t i2c_write(const i2c_config_t *config, uint8_t address,
                       const uint8_t *data, uint8_t length,
                       uint32_t timeout_ms) {
  if ((data == NULL) || (length == 0U))
    return I2C_STATUS_INVALID_ARGUMENT;
  uint32_t start = time_ms();
  i2c_status_t status = i2c_begin(config, address, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    return status;
  I2C_TypeDef *i2c = config->i2c;

  i2c->CR2 = ((uint32_t)address << 1U) |
             ((uint32_t)length << I2C_CR2_NBYTES_Pos) | I2C_CR2_AUTOEND |
             I2C_CR2_START;

  for (uint8_t i = 0; i < length; ++i) {
    status = i2c_wait(i2c, I2C_ISR_TXIS, start, timeout_ms);
    if (status != I2C_STATUS_OK)
      goto failed;
    i2c->TXDR = data[i];
  }
  status = i2c_wait(i2c, I2C_ISR_STOPF, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    goto failed;
  i2c_clear_flags(i2c);
  return I2C_STATUS_OK;
failed:
  i2c_abort(i2c);
  return status;
}

i2c_status_t i2c_read(const i2c_config_t *config, uint8_t address,
                      uint8_t *data, uint8_t length, uint32_t timeout_ms) {
  if ((data == NULL) || (length == 0U))
    return I2C_STATUS_INVALID_ARGUMENT;
  uint32_t start = time_ms();
  i2c_status_t status = i2c_begin(config, address, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    return status;
  I2C_TypeDef *i2c = config->i2c;

  i2c->CR2 = ((uint32_t)address << 1U) |
             ((uint32_t)length << I2C_CR2_NBYTES_Pos) | I2C_CR2_RD_WRN |
             I2C_CR2_AUTOEND | I2C_CR2_START;
  for (uint8_t i = 0; i < length; ++i) {
    status = i2c_wait(i2c, I2C_ISR_RXNE, start, timeout_ms);
    if (status != I2C_STATUS_OK)
      goto failed;
    data[i] = (uint8_t)i2c->RXDR;
  }
  status = i2c_wait(i2c, I2C_ISR_STOPF, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    goto failed;
  i2c_clear_flags(i2c);
  return I2C_STATUS_OK;
failed:
  i2c_abort(i2c);
  return status;
}

i2c_status_t i2c_write_read(const i2c_config_t *config, uint8_t address,
                            const uint8_t *tx, uint8_t tx_length, uint8_t *rx,
                            uint8_t rx_length, uint32_t timeout_ms) {
  if ((tx == NULL) || (rx == NULL) || (tx_length == 0U) || (rx_length == 0U))
    return I2C_STATUS_INVALID_ARGUMENT;
  uint32_t start = time_ms();
  i2c_status_t status = i2c_begin(config, address, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    return status;
  I2C_TypeDef *i2c = config->i2c;

  /* No AUTOEND in write phase; TC permits repeated START. */
  i2c->CR2 = ((uint32_t)address << 1U) |
             ((uint32_t)tx_length << I2C_CR2_NBYTES_Pos) | I2C_CR2_START;
  for (uint8_t i = 0; i < tx_length; ++i) {
    status = i2c_wait(i2c, I2C_ISR_TXIS, start, timeout_ms);
    if (status != I2C_STATUS_OK)
      goto failed;
    i2c->TXDR = tx[i];
  }
  status = i2c_wait(i2c, I2C_ISR_TC, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    goto failed;

  i2c->CR2 = ((uint32_t)address << 1U) |
             ((uint32_t)rx_length << I2C_CR2_NBYTES_Pos) | I2C_CR2_RD_WRN |
             I2C_CR2_AUTOEND | I2C_CR2_START;
  for (uint8_t i = 0; i < rx_length; ++i) {
    status = i2c_wait(i2c, I2C_ISR_RXNE, start, timeout_ms);
    if (status != I2C_STATUS_OK)
      goto failed;
    rx[i] = (uint8_t)i2c->RXDR;
  }
  status = i2c_wait(i2c, I2C_ISR_STOPF, start, timeout_ms);
  if (status != I2C_STATUS_OK)
    goto failed;
  i2c_clear_flags(i2c);
  return I2C_STATUS_OK;
failed:
  i2c_abort(i2c);
  return status;
}
