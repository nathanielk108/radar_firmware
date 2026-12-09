/* TIM2 register-model test. Build as in tests/pll_cw.c using -std=gnu11,
 * with this file as the only source. */
#include <assert.h>
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
#undef ERROR
#undef LPTR
#else
#include <sys/mman.h>
#endif
#include "stm32h7xx.h"
#include "stm32h7xx_ll_tim.h"
#define __DMB() ((void)0)
static uint32_t active_tim2_arr;
static void generate_update(TIM_TypeDef *timer) {
  LL_TIM_GenerateEvent_UPDATE(timer);
  timer->CNT = (timer->CR1 & TIM_CR1_DIR) ? timer->ARR : 0U;
  if (timer == TIM2)
    active_tim2_arr = timer->ARR;
}
#define LL_TIM_GenerateEvent_UPDATE(t) generate_update(t)
#include "../src/board/board_timer.c"
#include "../src/board/board_freq.c"

static void check_routing(bool txdata_clock, bool capture_marker) {
  assert(LL_GPIO_GetPinMode(GPIOA, LL_GPIO_PIN_0) ==
         (txdata_clock ? LL_GPIO_MODE_ALTERNATE : LL_GPIO_MODE_OUTPUT));
  if (txdata_clock)
    assert(LL_GPIO_GetAFPin_0_7(GPIOA, LL_GPIO_PIN_0) == LL_GPIO_AF_1);
#ifdef BOARD_J1_PIN6_SWO
  (void)capture_marker;
  assert(LL_GPIO_GetPinMode(GPIOB, LL_GPIO_PIN_3) == LL_GPIO_MODE_ALTERNATE);
  assert(LL_GPIO_GetAFPin_0_7(GPIOB, LL_GPIO_PIN_3) == LL_GPIO_AF_0);
#else
  assert(LL_GPIO_GetPinMode(GPIOB, LL_GPIO_PIN_3) ==
         (capture_marker ? LL_GPIO_MODE_ALTERNATE : LL_GPIO_MODE_OUTPUT));
  if (capture_marker)
    assert(LL_GPIO_GetAFPin_0_7(GPIOB, LL_GPIO_PIN_3) == LL_GPIO_AF_1);
  else
    assert(GPIOB->BSRR == (LL_GPIO_PIN_3 << 16U));
#endif
}

uint32_t time_ms(void) { return 0; }
bool time_expired(uint32_t start, uint32_t duration) {
  return time_ms() - start >= duration;
}

static void map_registers(uintptr_t base) {
  void *block = (void *)(base & ~(uintptr_t)65535U);
#ifdef _WIN32
  assert(VirtualAlloc(block, 65536, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) ==
         block);
#else
  assert(mmap(block, 65536, PROT_READ | PROT_WRITE,
              MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1,
              0) == block);
#endif
}

static void check_symbols(uint32_t bits, uint8_t count, uint16_t period) {
  assert(board_timer_symbols_start(bits, count, period));
  uint32_t ticks = period * (PLATFORM_APB_TIMER_HZ / 1000000U);
  check_routing(true, false);
  assert(TIM2->CR1 & TIM_CR1_CEN);
  assert(TIM2->DIER == TIM_DIER_UDE && TIM2->ARR == ticks - 1U);
  assert(TIM2->ARR != 0 && TIM2->PSC == 0);
  assert(TIM2->CCMR1 & TIM_CCMR1_OC1PE);
  assert(DMA2_Stream3->NDTR == count && (DMA2_Stream3->CR & DMA_SxCR_CIRC));
  assert(DMA2_Stream3->PAR == (uint32_t)(uintptr_t)&TIM2->CCR1);
  assert(DMA2_Stream3->M0AR == (uint32_t)(uintptr_t)txdata_compares);
  assert(LL_DMA_GetPeriphRequest(DMA2, DMA_TXDATA) == LL_DMAMUX1_REQ_TIM2_UP);

  /* Each update latches the current CCR preload before DMA writes the next. */
  uint32_t preload = TIM2->CCR1;
  for (unsigned i = 0; i < 2U * count; ++i) {
    unsigned position = i % count;
    uint32_t symbol = (bits >> (count - 1U - position)) & 1U;
    assert(preload == symbol * ticks);
    preload = txdata_compares[position];
  }
  assert(!board_timer_symbols_error());
  DMA2->LISR = DMA_LISR_TEIF3;
  assert(board_timer_symbols_error());
  assert(board_timer_txdata_stop());
  check_routing(false, false);
  assert(!TIM2->DIER && !(DMA2_Stream3->CR & DMA_SxCR_EN));
  DMA2->LISR = 0; /* Model the hardware flag clear. */
}

static void check_capture_marker(uint16_t chirps) {
  const bool train = chirps > 1U;
  const board_chirp_timing_t timing = {
      .adc_start_ticks = 480U, .first_step_ticks = 1014U,
      .step_period_ticks = 300U, .step_high_ticks = 150U,
      .end_ticks = train ? 187440U : 78480U,
      .reset_ticks = train ? 87480U : 0U,
      .step_count = 254U, .chirp_count = chirps};
  TIM16->CR1 = TIM_CR1_OPM;
  assert(board_timer_chirp_prepare(&timing));
  assert(!(TIM2->CR1 & TIM_CR1_CEN));
  board_timer_chirp_start();
  check_routing(true, true);
  assert(TIM2->CR1 & TIM_CR1_CEN);

  /* Active-high PWM2 rises with the last sweep-clock fall and clears on
   * update. The extra train reset edge must not produce a second marker. */
  assert(LL_TIM_OC_GetMode(TIM2, LL_TIM_CHANNEL_CH2) == LL_TIM_OCMODE_PWM2);
  assert((TIM2->CCER & (TIM_CCER_CC2E | TIM_CCER_CC2P)) == TIM_CCER_CC2E);
  assert(TIM2->CCR2 == 77064U && TIM2->ARR + 1U == timing.end_ticks);
  assert(!train || TIM2->CCR2 < timing.reset_ticks);
  assert(LL_TIM_OC_GetMode(TIM2, LL_TIM_CHANNEL_CH1) == LL_TIM_OCMODE_TOGGLE);
  assert(TIM2->CCR1 == timing.first_step_ticks);
  assert(txdata_compares[2U * (timing.step_count - 1U)] == TIM2->CCR2);
  if (train)
    assert(txdata_compares[2U * timing.step_count - 1U] == timing.reset_ticks);

  /* ADC timing remains an independent compare request at 2 us. */
  assert(TIM2->CCR4 == timing.adc_start_ticks);
  assert((TIM2->DIER & (TIM_DIER_CC4DE | TIM_DIER_CC2DE)) == TIM_DIER_CC4DE);
  assert(LL_DMA_GetPeriphRequest(DMA2, DMA_ADC_START) ==
         LL_DMAMUX1_REQ_TIM2_CH4);
  assert(DMA2_Stream4->PAR == (uint32_t)(uintptr_t)&TIM16->CR1);
  assert(DMA2_Stream4->NDTR == chirps);
  if (train) {
    assert(DMA2_Stream5->NDTR == chirps);
    for (uint16_t i = 0; i < chirps; ++i) {
      bool last = i + 1U == chirps;
      assert(((train_stop_cr1[i] & TIM_CR1_OPM) != 0U) == last);
    }
  } else {
    assert(TIM2->CR1 & TIM_CR1_OPM);
  }

  /* Cancel while PWM2 would be high. The physical pin must return low
   * immediately without waiting for the interval to finish. */
  TIM2->CNT = TIM2->CCR2 + 1U;
  assert(board_timer_txdata_stop());
  check_routing(false, false);
  assert(!(TIM2->CR1 & TIM_CR1_CEN));
  TIM2->CNT = 0U; /* Mimic the timer peripheral reset before the next case. */
}

static void check_scope_marker(uint16_t chirps) {
  const board_chirp_timing_t timing = {
      .first_step_ticks = 300U, .step_period_ticks = 300U,
      .step_high_ticks = 150U, .end_ticks = 120000U,
      .reset_ticks = chirps > 1U ? 76500U : 0U,
      .step_count = 254U, .chirp_count = chirps};
  /* Leave the ADC timer unconfigured. Scope mode must not touch it. */
  TIM16->CR1 = 0U;
  TIM2->DIER = TIM2->CCER = 0U; /* Model TIM2 hardware reset. */
  assert(board_timer_scope_prepare(&timing));
  assert(!TIM16->CR1 && !(TIM2->DIER & TIM_DIER_CC4DE) && !(TIM2->CCER & TIM_CCER_CC4E));
  assert((TIM2->DIER & TIM_DIER_CC2DE) && TIM2->CCR2 == 76350U);
  assert(LL_TIM_OC_GetMode(TIM2, LL_TIM_CHANNEL_CH2) == LL_TIM_OCMODE_PWM2);
  assert(LL_DMA_GetPeriphRequest(DMA2, DMA_ADC_START) == LL_DMAMUX1_REQ_TIM2_CH2);
  assert(LL_DMA_GetDataTransferDirection(DMA2, DMA_ADC_START) == LL_DMA_DIRECTION_PERIPH_TO_MEMORY);
  assert(DMA2_Stream4->PAR == (uint32_t)(uintptr_t)&TIM5->CNT);
  assert(DMA2_Stream4->M0AR == (uint32_t)(uintptr_t)marker_us);
  assert(DMA2_Stream4->NDTR == chirps && board_timer_scope_marker_count() == 0U);
  for (uint16_t i = 0; i < chirps; ++i) {
    uint32_t observed = UINT32_MAX - 100U + 500U * i;
    marker_us[i] = observed;
    --DMA2_Stream4->NDTR;
    assert(board_timer_scope_marker_count() == i + 1U);
    assert(board_timer_scope_marker_us(i) == observed);
  }
  assert(board_timer_txdata_stop() && !(TIM2->DIER & TIM_DIER_CC2DE));
}

/* Model DMA requests using the configured source, destination and circular
 * index. A TIM2 rollover latches ARR before the slave compares request DMA. */
typedef struct {
  const uint32_t *words;
  volatile uint32_t *target;
  uint32_t index, count;
} dma_transfer_t;

static dma_transfer_t check_transfer(uint32_t stream, uint32_t request,
                                     const uint32_t *words,
                                     volatile uint32_t *target) {
  assert(LL_DMA_IsEnabledStream(DMA2, stream));
  assert(LL_DMA_GetPeriphRequest(DMA2, stream) == request);
  assert(LL_DMA_GetPeriphAddress(DMA2, stream) == (uint32_t)(uintptr_t)target);
  assert(LL_DMA_GetMemoryAddress(DMA2, stream) == (uint32_t)(uintptr_t)words);
  assert(LL_DMA_GetMode(DMA2, stream) == LL_DMA_MODE_CIRCULAR);
  uint32_t count = LL_DMA_GetDataLength(DMA2, stream);
  assert(count && (count == 1U ||
         LL_DMA_GetMemoryIncMode(DMA2, stream) == LL_DMA_MEMORY_INCREMENT));
  return (dma_transfer_t){.words = words, .target = target, .count = count};
}

static void fire(dma_transfer_t *transfer) {
  *transfer->target = transfer->words[transfer->index];
  if (++transfer->index == transfer->count)
    transfer->index = 0;
}

static void check_saw(uint32_t steps, uint32_t delay) {
  const uint32_t step = 480U;
  assert(board_timer_saw_start(step, steps, delay));
  check_routing(true, false); /* Bench marker uses GPIO BSRR, TXDATA uses PWM. */
  assert(LL_TIM_OC_GetMode(TIM2, LL_TIM_CHANNEL_CH1) == LL_TIM_OCMODE_PWM1);
  assert(TIM2->CCER & TIM_CCER_CC1E);
  assert(TIM2->CCR1 == step / 2U && TIM2->CNT == TIM2->CCR1);
  assert(active_tim2_arr + 1U - TIM2->CNT == step); /* Low until step one. */
  assert((TIM2->CR2 & TIM_CR2_MMS) == LL_TIM_TRGO_UPDATE);
  assert((TIM2->CR1 & (TIM_CR1_CEN | TIM_CR1_ARPE)) ==
         (TIM_CR1_CEN | TIM_CR1_ARPE));
  assert((TIM1->SMCR & (TIM_SMCR_SMS | TIM_SMCR_TS)) ==
         (LL_TIM_CLOCKSOURCE_EXT_MODE1 | LL_TIM_TS_ITR1));
  assert((TIM1->CR1 & (TIM_CR1_CEN | TIM_CR1_DIR | TIM_CR1_ARPE)) ==
         (TIM_CR1_CEN | TIM_CR1_DIR | TIM_CR1_ARPE));

  dma_transfer_t mark = check_transfer(DMA_TXDATA, LL_DMAMUX1_REQ_TIM1_CH1,
                                       saw_marker, &GPIOB->BSRR);
  dma_transfer_t clear = check_transfer(DMA_ADC_START, LL_DMAMUX1_REQ_TIM1_UP,
                                        &saw_marker_clear, &GPIOB->BSRR);
  dma_transfer_t chunk = {0}, dwell = {0}, resume = {0};
  uint32_t requests = TIM_DIER_CC1DE | TIM_DIER_UDE;
  if (steps >= 65536U) {
    chunk = check_transfer(DMA_TRAIN_STOP, LL_DMAMUX1_REQ_TIM1_CH2,
                           saw_next_arr, &TIM1->ARR);
    requests |= TIM_DIER_CC2DE;
  }
  if (delay) {
    dwell = check_transfer(DMA_SAW_DWELL, LL_DMAMUX1_REQ_TIM1_CH3,
                           saw_step_arr, &TIM2->ARR);
    resume = check_transfer(DMA_SAW_RESUME, LL_DMAMUX1_REQ_TIM1_CH4,
                            &saw_normal_arr, &TIM2->ARR);
    requests |= TIM_DIER_CC3DE | TIM_DIER_CC4DE;
  }
  assert(TIM1->DIER == requests);

  bool marker_high = false;
  for (unsigned cycle = 0; cycle < 3; ++cycle) {
    for (uint32_t edge = 1U; edge <= steps + 1U; ++edge) {
      uint32_t period = TIM2->ARR + 1U; /* Duration after this rising edge. */
      GPIOB->BSRR = 0U;
      if (TIM1->CNT == 0U) {
        TIM1->CNT = TIM1->ARR;
        assert(TIM1->CNT && TIM1->CNT <= UINT16_MAX);
        fire(&clear);
      } else {
        --TIM1->CNT;
      }
      if (TIM1->CNT == TIM1->CCR1)
        fire(&mark);
      if (chunk.count && TIM1->CNT == TIM1->CCR2)
        fire(&chunk);
      if (delay && TIM1->CNT == TIM1->CCR3)
        fire(&dwell);
      if (delay && TIM1->CNT == TIM1->CCR4)
        fire(&resume);
      if (GPIOB->BSRR & GPIO_BSRR_BS3)
        marker_high = true;
      if (GPIOB->BSRR & GPIO_BSRR_BR3)
        marker_high = false;
      assert(marker_high == (edge == steps));
      assert(period == step + (edge == steps + 1U ? delay : 0U));
    }
  }
  assert(!board_timer_saw_has_error());
  DMA2->HISR = DMA_HISR_TEIF6;
  assert(board_timer_saw_has_error());
  DMA2->HISR = 0;
  assert(board_timer_txdata_stop());
  assert(!TIM1->DIER && !(TIM1->CR1 & TIM_CR1_CEN));
  assert(!(TIM2->CR1 & TIM_CR1_CEN));
  for (unsigned stream = DMA_TXDATA; stream <= DMA_SAW_RESUME; ++stream)
    assert(!LL_DMA_IsEnabledStream(DMA2, stream));
  check_routing(false, false);
}

int main(void) {
  map_registers(TIM2_BASE);
  map_registers(TIM16_BASE);
  map_registers(RCC_BASE);
  map_registers(DMA2_BASE); /* Includes DMAMUX1. */
#ifdef BOARD_J1_PIN6_SWO
  /* Represent the AF0 routing established by debug_swo_init(). */
  LL_GPIO_SetPinMode(GPIOB, LL_GPIO_PIN_3, LL_GPIO_MODE_ALTERNATE);
#endif
  assert(!board_timer_symbols_start(0, 0, 1));
  assert(!board_timer_symbols_start(4, 2, 1));
  assert(!board_timer_symbols_start(0, 33, 1));
  assert(!board_timer_symbols_start(0, 1, 0));
  check_capture_marker(1U);
  check_capture_marker(2U);
  check_capture_marker(64U);
  check_scope_marker(1U);
  check_scope_marker(64U);
  check_symbols(0x2d, 8, 100); /* 00101101 */
  check_symbols(UINT32_C(0x80000001), 32, 1);
  check_symbols(1, 1, UINT16_MAX);
  check_saw(120U, 12000U);
  check_saw(120U, 0U);
  check_saw(1U, 12000U);
  check_saw(65535U, 12000U);
  check_saw(65536U, 12000U);
  check_saw(0xFFFFFU, 12000U);
  return 0;
}
