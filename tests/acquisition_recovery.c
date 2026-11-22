/* Native register-model regression for an interrupted SPI/DMA shutdown.
 * Run on Linux from the repository root:
 * cube=vendor/STM32CubeH7/Drivers
 * cc -std=gnu11 -O2 -no-pie -DSTM32H743xx -Iinclude \
 *   -isystem $cube/CMSIS/Include -isystem $cube/CMSIS/Device/ST/STM32H7xx/Include \
 *   -isystem $cube/STM32H7xx_HAL_Driver/Inc -Wno-pointer-to-int-cast \
 *   -Wno-int-to-pointer-cast tests/acquisition_recovery.c -o /tmp/acq_recovery
 * /tmp/acq_recovery
 */
#include <assert.h>
#include <sys/mman.h>
#include "board/board_spi.h"
#include "stm32h7xx_ll_dma.h"
#include "stm32h7xx_ll_gpio.h"
#include "stm32h7xx_ll_spi.h"
#include "stm32h7xx_ll_tim.h"

/* CMSIS interrupt and barrier instructions require an ARM core. */
#define __DMB() ((void)0)
#define __get_PRIMASK() 0U
#define __disable_irq() ((void)0)
#define __set_PRIMASK(x) ((void)(x))
#undef NVIC_ClearPendingIRQ
#define NVIC_ClearPendingIRQ(x) ((void)(x))

#include "../src/services/acquisition.c"

const spi_config_t adc_master_spi_config = {.baud_divider = SPI_DIV_16};
uint32_t SystemCoreClock = 480000000U;
static uint32_t now;
static unsigned int init_calls;

void board_timer_adc_init(void) {}
void board_dma_adc_init(void) { ++init_calls; }
void board_dma_adc_enable_irqs(void) {
  assert(LL_GPIO_GetPinMode(ADC_A_CS_PORT, 1UL << ADC_A_CS_PIN) ==
         LL_GPIO_MODE_OUTPUT);
  assert(ADC_A_CS_PORT->BSRR == (1UL << ADC_A_CS_PIN));
  assert(LL_SPI_GetBaudRatePrescaler(SPI5) == LL_SPI_BAUDRATEPRESCALER_DIV16);
}
void time_delay_us(uint32_t elapsed) { (void)elapsed; }
uint32_t time_us(void) { return now * 1000U; }
uint32_t time_ms(void) {
  /* A timer update writes UIF as it loads RCR. */
  if (TIM16->EGR & TIM_EGR_UG) {
    TIM16->SR |= TIM_SR_UIF;
    TIM16->EGR = 0;
  }
  return now++;
}
bool time_expired(uint32_t started, uint32_t duration) {
  return time_ms() - started >= duration;
}

static void map_register_page(uintptr_t address) {
  void *page = (void *)(address & ~(uintptr_t)4095U);
  assert(mmap(page, 4096, PROT_READ | PROT_WRITE,
              MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0) == page);
}

int main(void) {
  map_register_page(SPI4_BASE);
  map_register_page(SPI5_BASE);
  map_register_page(GPIOF_BASE);
  map_register_page(DMA2_BASE); /* DMAMUX1 shares this page. */
  map_register_page(TIM16_BASE);

  const acquisition_timed_config_t config = {400000U, 64U};
  assert(acquisition_burst_arm(61U) == ACQUISITION_NOT_READY);
  assert(acquisition_timed_init(&config) == ACQUISITION_NOT_READY);
  assert(init_calls == 0);
  assert(acquisition_init() == ACQUISITION_OK);
  assert(acquisition_burst_arm(61U) == ACQUISITION_OK);
  assert(acquisition_burst_arm(61U) == ACQUISITION_BUSY);

  /* CSTART stays set despite CSUSP until the simulated fault clears. */
  assert(SPI5->CR1 & SPI_CR1_CSTART);
  assert(acquisition_burst_stop() == ACQUISITION_SPI_ERROR);
  assert(!acquisition_active());
  assert(acquisition_burst_arm(61U) == ACQUISITION_SPI_ERROR);
  assert(init_calls == 2 && !acquisition_active());
  assert(acquisition_timed_init(&config) == ACQUISITION_SPI_ERROR);
  assert(init_calls == 3 && !acquisition_active());

  SPI5->CR1 &= ~SPI_CR1_CSTART;
  assert(acquisition_timed_init(&config) == ACQUISITION_OK);
  assert(init_calls == 4);
  assert(acquisition_burst_arm(61U) == ACQUISITION_NOT_READY);
  assert(init_calls == 4);
  assert(acquisition_timed_deinit() == ACQUISITION_OK);
  assert(LL_SPI_GetBaudRatePrescaler(SPI5) == LL_SPI_BAUDRATEPRESCALER_DIV16);

  assert(acquisition_burst_arm(61U) == ACQUISITION_OK);
  assert(acquisition_burst_stop() == ACQUISITION_SPI_ERROR);
  SPI5->CR1 &= ~SPI_CR1_CSTART;
  assert(acquisition_burst_arm(61U) == ACQUISITION_OK);
  assert(init_calls == 5 && acquisition_active());

  /* A completed count can coexist with a pending FIFO error. If the ISR has
   * not run yet, finishing the burst must still reject the block. */
  SPI5->CR1 &= ~SPI_CR1_CSTART;
  SPI5->SR = SPI_SR_TXC;
  TIM16->SR = TIM_SR_UIF;
  LL_DMA_SetDataLength(DMA2, DMA_RX_A, 0U);
  LL_DMA_SetDataLength(DMA2, DMA_RX_B, 0U);
  DMA2->LISR = DMA_LISR_FEIF2;
  acquisition_block_t block = {0};
  assert(acquisition_burst_finish(&block) == ACQUISITION_DMA_ERROR);
  assert(!acquisition_active() && !block.a && !block.b);
  return 0;
}
