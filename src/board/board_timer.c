#include "board/board_timer.h"

#include "board/board_freq.h"
#include "board/board_pins.h"
#include "platform/clock.h"
#include "platform/time.h"
#include "stm32h7xx_ll_bus.h"
#include "stm32h7xx_ll_dma.h"
#include "stm32h7xx_ll_tim.h"

#define DMA_TXDATA LL_DMA_STREAM_3
#define DMA_ADC_START LL_DMA_STREAM_4
#define DMA_TRAIN_STOP LL_DMA_STREAM_5
#define DMA_SAW_DWELL LL_DMA_STREAM_6
#define DMA_SAW_RESUME LL_DMA_STREAM_7
#define DMA_TXDATA_ERRORS (DMA_LISR_TEIF3 | DMA_LISR_DMEIF3 | DMA_LISR_FEIF3)
#define DMA_ADC_START_ERRORS (DMA_HISR_TEIF4 | DMA_HISR_DMEIF4 | DMA_HISR_FEIF4)
#define DMA_TRAIN_STOP_ERRORS (DMA_HISR_TEIF5 | DMA_HISR_DMEIF5 | DMA_HISR_FEIF5)
#define DMA_SAW_ERRORS (DMA_HISR_TEIF6 | DMA_HISR_DMEIF6 | DMA_HISR_FEIF6 | \
                        DMA_HISR_TEIF7 | DMA_HISR_DMEIF7 | DMA_HISR_FEIF7)
#define DMA_BUFFER __attribute__((section(".dma_buffer"), aligned(32)))
#define OPM_GUARD_TICKS 2400U /* 10 us for the last TIM2 CR1 DMA write. */

/* Both TXDATA modes feed TIM2_CCR1 using DMA2 stream 3. */
DMA_BUFFER static uint32_t txdata_compares[2U * (BOARD_CHIRP_MAX_STEPS + 1U)];
DMA_BUFFER static uint32_t adc_start_cr1;
DMA_BUFFER static uint32_t train_stop_cr1[BOARD_CHIRP_MAX_COUNT];
DMA_BUFFER static volatile uint32_t marker_us[BOARD_CHIRP_MAX_COUNT];
static uint16_t marker_capacity;
static uint32_t final_edge_count;

/* The ADF4158 has a 20-bit step count. TIM1 counts the steps plus reset
 * in chunks of at most 65536. Every element below is used once per chunk. */
#define SAW_MAX_STEPS 0xFFFFFU
#define SAW_MAX_CHUNKS 16U
DMA_BUFFER static uint32_t saw_next_arr[SAW_MAX_CHUNKS];
DMA_BUFFER static uint32_t saw_marker[SAW_MAX_CHUNKS];
DMA_BUFFER static uint32_t saw_step_arr[SAW_MAX_CHUNKS];
DMA_BUFFER static uint32_t saw_marker_clear, saw_normal_arr;

void board_timer_adc_init(void) {
  LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_TIM16);
}

static bool valid_timing(const board_chirp_timing_t *timing) {
  if (!timing || !timing->step_count ||
      timing->step_count > BOARD_CHIRP_MAX_STEPS || !timing->chirp_count ||
      timing->chirp_count > BOARD_CHIRP_MAX_COUNT ||
      timing->adc_start_ticks >= timing->first_step_ticks ||
      !timing->step_high_ticks ||
      timing->step_high_ticks >= timing->step_period_ticks)
    return false;

  uint64_t last_edge =
      (uint64_t)timing->first_step_ticks +
      (uint64_t)(timing->step_count - 1U) * timing->step_period_ticks +
      timing->step_high_ticks;
  if (timing->chirp_count == 1U)
    return !timing->reset_ticks && last_edge < timing->end_ticks;
  return timing->reset_ticks > last_edge &&
         (uint64_t)timing->reset_ticks + timing->step_high_ticks +
                 OPM_GUARD_TICKS < timing->end_ticks;
}

static void configure_dma(uint32_t stream, uint32_t request,
                          const uint32_t *source, volatile uint32_t *target,
                          uint32_t count, uint32_t options) {
  LL_DMA_ConfigTransfer(DMA2, stream,
                        LL_DMA_DIRECTION_MEMORY_TO_PERIPH |
                            LL_DMA_PRIORITY_HIGH | LL_DMA_PERIPH_NOINCREMENT |
                            LL_DMA_PDATAALIGN_WORD | LL_DMA_MDATAALIGN_WORD |
                            options);
  LL_DMA_ConfigAddresses(DMA2, stream, (uint32_t)(uintptr_t)source,
                         (uint32_t)(uintptr_t)target,
                         LL_DMA_DIRECTION_MEMORY_TO_PERIPH);
  LL_DMA_SetDataLength(DMA2, stream, count);
  LL_DMA_SetPeriphRequest(DMA2, stream, request);
  LL_DMA_EnableStream(DMA2, stream);
}

static bool prepare_txdata(void) {
  LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_TIM2);
  LL_AHB1_GRP1_EnableClock(LL_AHB1_GRP1_PERIPH_DMA2);
  if (!board_timer_txdata_stop())
    return false;

  /* Reset CH1's toggle state while the pin is held low by GPIO. */
  LL_APB1_GRP1_ForceReset(LL_APB1_GRP1_PERIPH_TIM2);
  LL_APB1_GRP1_ReleaseReset(LL_APB1_GRP1_PERIPH_TIM2);
  return true;
}

static bool prepare_chirp(const board_chirp_timing_t *timing, bool scope) {
  if (!valid_timing(timing) || !prepare_txdata())
    return false;
  bool train = timing->chirp_count > 1U;
  TIM2->CR1 = train ? 0U : TIM_CR1_OPM;
  TIM2->ARR = timing->end_ticks - 1U;
  TIM2->CCR1 = timing->first_step_ticks;
  LL_TIM_OC_SetMode(TIM2, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_TOGGLE);

  /* CH1 toggles at CCR1 and loads the next edge in the current interval. */
  uint32_t rise = timing->first_step_ticks;
  uint32_t count = 0U;
  for (uint32_t step = 0U; step < timing->step_count; ++step) {
    if (step)
      txdata_compares[count++] = rise;
    txdata_compares[count++] = rise + timing->step_high_ticks;
    rise += timing->step_period_ticks;
  }
  /* Mark the final step's falling edge, before any sawtooth reset pulse. */
  TIM2->CCR2 = txdata_compares[count - 1U];
  LL_TIM_OC_SetMode(TIM2, LL_TIM_CHANNEL_CH2, LL_TIM_OCMODE_PWM2);
  LL_TIM_CC_EnableChannel(TIM2, LL_TIM_CHANNEL_CH1 | LL_TIM_CHANNEL_CH2);
  LL_TIM_GenerateEvent_UPDATE(TIM2);
  TIM2->SR = 0U;
  if (train) {
    txdata_compares[count++] = timing->reset_ticks;
    txdata_compares[count++] = timing->reset_ticks + timing->step_high_ticks;
    /* Reset-pulse fall loads the first edge in the next timer interval. */
    txdata_compares[count++] = timing->first_step_ticks;
    for (uint16_t i = 0; i < timing->chirp_count; ++i)
      train_stop_cr1[i] = TIM_CR1_CEN;
    train_stop_cr1[timing->chirp_count - 1U] |= TIM_CR1_OPM;
    TIM2->CCR3 = timing->end_ticks - OPM_GUARD_TICKS;
    LL_TIM_CC_EnableChannel(TIM2, LL_TIM_CHANNEL_CH3);
  }
  final_edge_count = train ? count : 0U;
  __DMB();
  uint32_t edge_mode = train ? LL_DMA_MODE_CIRCULAR : LL_DMA_MODE_NORMAL;
  configure_dma(DMA_TXDATA, LL_DMAMUX1_REQ_TIM2_CH1, txdata_compares,
                &TIM2->CCR1, count, edge_mode | LL_DMA_MEMORY_INCREMENT);
  if (scope) {
    marker_capacity = timing->chirp_count;
    /* The request is generated by the same compare that drives PB3. Read
     * TIM5 instead of TIM2, so this clock also timestamps the IMU edges. */
    LL_DMA_ConfigTransfer(DMA2, DMA_ADC_START,
                          LL_DMA_DIRECTION_PERIPH_TO_MEMORY | LL_DMA_MODE_NORMAL |
                          LL_DMA_PRIORITY_HIGH | LL_DMA_PERIPH_NOINCREMENT |
                          LL_DMA_MEMORY_INCREMENT | LL_DMA_PDATAALIGN_WORD |
                          LL_DMA_MDATAALIGN_WORD);
    LL_DMA_ConfigAddresses(DMA2, DMA_ADC_START, (uint32_t)(uintptr_t)&TIM5->CNT,
                           (uint32_t)(uintptr_t)marker_us,
                           LL_DMA_DIRECTION_PERIPH_TO_MEMORY);
    LL_DMA_SetDataLength(DMA2, DMA_ADC_START, marker_capacity);
    LL_DMA_SetPeriphRequest(DMA2, DMA_ADC_START, LL_DMAMUX1_REQ_TIM2_CH2);
    LL_DMA_EnableStream(DMA2, DMA_ADC_START);
    LL_TIM_EnableDMAReq_CC2(TIM2);
  } else {
    TIM2->CCR4 = timing->adc_start_ticks;
    LL_TIM_CC_EnableChannel(TIM2, LL_TIM_CHANNEL_CH4);
    adc_start_cr1 = TIM16->CR1 | TIM_CR1_CEN;
    __DMB();
    configure_dma(DMA_ADC_START, LL_DMAMUX1_REQ_TIM2_CH4, &adc_start_cr1,
                  &TIM16->CR1, timing->chirp_count,
                  LL_DMA_MODE_NORMAL | LL_DMA_MEMORY_NOINCREMENT);
    LL_TIM_EnableDMAReq_CC4(TIM2);
  }
  if (train) {
    configure_dma(DMA_TRAIN_STOP, LL_DMAMUX1_REQ_TIM2_CH3, train_stop_cr1,
                  &TIM2->CR1, timing->chirp_count,
                  LL_DMA_MODE_NORMAL | LL_DMA_MEMORY_INCREMENT);
    LL_TIM_EnableDMAReq_CC3(TIM2);
  }

  board_freq_use_txdata_timer();
  board_freq_scope_trigger_timer();
  LL_TIM_EnableDMAReq_CC1(TIM2);
  return true;
}

bool board_timer_chirp_prepare(const board_chirp_timing_t *timing) {
  return timing && timing->adc_start_ticks && !LL_TIM_IsEnabledCounter(TIM16) &&
         (TIM16->CR1 & TIM_CR1_OPM) && prepare_chirp(timing, false);
}

bool board_timer_scope_prepare(const board_chirp_timing_t *timing) {
  return timing && !timing->adc_start_ticks && prepare_chirp(timing, true);
}

uint16_t board_timer_scope_marker_count(void) {
  uint32_t left = LL_DMA_GetDataLength(DMA2, DMA_ADC_START);
  __DMB();
  return left <= marker_capacity ? (uint16_t)(marker_capacity - left) : 0U;
}

uint32_t board_timer_scope_marker_us(uint16_t index) { return marker_us[index]; }

void board_timer_chirp_start(void) { LL_TIM_EnableCounter(TIM2); }

bool board_timer_chirp_complete(void) {
  return !LL_TIM_IsEnabledCounter(TIM2) && LL_TIM_IsActiveFlag_UPDATE(TIM2) &&
         LL_DMA_GetDataLength(DMA2, DMA_TXDATA) == final_edge_count &&
         LL_DMA_GetDataLength(DMA2, DMA_ADC_START) == 0U &&
         (!final_edge_count ||
          LL_DMA_GetDataLength(DMA2, DMA_TRAIN_STOP) == 0U);
}

bool board_timer_chirp_has_error(void) {
  return (DMA2->LISR & DMA_TXDATA_ERRORS) != 0U ||
         (DMA2->HISR & (DMA_ADC_START_ERRORS | DMA_TRAIN_STOP_ERRORS)) != 0U;
}

bool board_timer_symbols_start(uint32_t bits, uint8_t count,
                               uint16_t symbol_us) {
  if (!count || count > 32U || (count < 32U && (bits >> count)) || !symbol_us ||
      !prepare_txdata())
    return false;

  _Static_assert(PLATFORM_APB_TIMER_HZ % 1000000U == 0U, "TIM2 symbol clock");
  /* TIM2 stops counting at ARR=0. Kernel ticks cover even a 1 us symbol. */
  const uint32_t period_ticks = symbol_us * (PLATFORM_APB_TIMER_HZ / 1000000U);
  TIM2->ARR = period_ticks - 1U;
  LL_TIM_OC_SetMode(TIM2, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_PWM1);
  LL_TIM_OC_EnablePreload(TIM2, LL_TIM_CHANNEL_CH1);
  LL_TIM_CC_EnableChannel(TIM2, LL_TIM_CHANNEL_CH1);
  LL_TIM_GenerateEvent_UPDATE(TIM2); /* Latch idle-low CCR1 = 0. */
  TIM2->SR = 0U;

  /* UPDATE latches the preload, then requests the next value via DMA.
   * Prime symbol 1 and rotate the circular DMA buffer to start at symbol 2. */
  const uint32_t first = ((bits >> (count - 1U)) & 1U) ? period_ticks : 0U;
  TIM2->CCR1 = first;
  for (unsigned i = 1U; i < count; ++i)
    txdata_compares[i - 1U] =
        ((bits >> (count - 1U - i)) & 1U) ? period_ticks : 0U;
  txdata_compares[count - 1U] = first;
  __DMB();
  configure_dma(DMA_TXDATA, LL_DMAMUX1_REQ_TIM2_UP, txdata_compares,
                &TIM2->CCR1, count,
                LL_DMA_MODE_CIRCULAR | LL_DMA_MEMORY_INCREMENT);
  board_freq_use_txdata_timer();
  LL_TIM_EnableDMAReq_UPDATE(TIM2);
  LL_TIM_EnableCounter(TIM2);
  return true;
}

bool board_timer_symbols_error(void) {
  return (DMA2->LISR & DMA_TXDATA_ERRORS) != 0U;
}

bool board_timer_saw_start(uint32_t step_ticks, uint32_t steps,
                           uint32_t delay_ticks) {
  if (!steps || steps > SAW_MAX_STEPS || step_ticks < 2U ||
      delay_ticks > UINT32_MAX - step_ticks || !prepare_txdata())
    return false;

  LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_TIM1);
  LL_APB2_GRP1_ForceReset(LL_APB2_GRP1_PERIPH_TIM1);
  LL_APB2_GRP1_ReleaseReset(LL_APB2_GRP1_PERIPH_TIM1);
  saw_marker_clear = 1UL << (SCOPE_TRIGGER_PIN + 16U);
  saw_normal_arr = step_ticks - 1U;
  uint32_t count = 0, first_arr = 0;
  for (uint32_t left = steps + 1U; left;) {
    uint32_t length = left > 65536U ? 65536U : left;
    if (left - length == 1U)
      --length; /* Neither chunk can have ARR=0, which stops the timer. */
    left -= length;
    if (count)
      saw_next_arr[count - 1U] = length - 1U;
    else
      first_arr = length - 1U;
    saw_marker[count] = left ? 0U : 1UL << SCOPE_TRIGGER_PIN;
    saw_step_arr[count] = saw_normal_arr + (left ? 0U : delay_ticks);
    ++count;
  }
  saw_next_arr[count - 1U] = first_arr;

  /* TIM2 drives TXDATA high at each rollover. Start on the low portion of
   * an initial interval so selecting AF and enabling CEN cannot step the PLL. */
  TIM2->CR1 = TIM_CR1_ARPE;
  TIM2->CCR1 = step_ticks / 2U;
  TIM2->ARR = step_ticks + TIM2->CCR1 - 1U;
  LL_TIM_OC_SetMode(TIM2, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_PWM1);
  LL_TIM_GenerateEvent_UPDATE(TIM2);
  TIM2->CNT = TIM2->CCR1;
  TIM2->ARR = saw_normal_arr;
  LL_TIM_CC_EnableChannel(TIM2, LL_TIM_CHANNEL_CH1);
  LL_TIM_SetTriggerOutput(TIM2, LL_TIM_TRGO_UPDATE);
  TIM2->SR = 0;

  /* TIM1 decrements once per actual TXDATA rising edge (RM0433 Table 336).
   * In the last chunk CNT=0 is the final frequency step. The next underflow
   * is the sawtooth reset step. Its longer TIM2 period holds the PLL at base. */
  TIM1->CR1 = TIM_CR1_DIR | TIM_CR1_ARPE;
  TIM1->ARR = first_arr;
  LL_TIM_GenerateEvent_UPDATE(TIM1);
  TIM1->CCR1 = TIM1->CCR2 = TIM1->CCR3 = 0U;
  TIM1->CCR4 = first_arr; /* Matches at reset, as the first chunk reloads. */
  LL_TIM_SetTriggerInput(TIM1, LL_TIM_TS_ITR1);
  LL_TIM_SetClockSource(TIM1, LL_TIM_CLOCKSOURCE_EXT_MODE1);
  TIM1->SR = 0;
  __DMB();

  const uint32_t table = LL_DMA_MODE_CIRCULAR | LL_DMA_MEMORY_INCREMENT;
  const uint32_t repeat = LL_DMA_MODE_CIRCULAR | LL_DMA_MEMORY_NOINCREMENT;
  configure_dma(DMA_TXDATA, LL_DMAMUX1_REQ_TIM1_CH1, saw_marker,
                &SCOPE_TRIGGER_PORT->BSRR, count, table);
  configure_dma(DMA_ADC_START, LL_DMAMUX1_REQ_TIM1_UP, &saw_marker_clear,
                &SCOPE_TRIGGER_PORT->BSRR, 1U, repeat);
  TIM1->DIER = TIM_DIER_CC1DE | TIM_DIER_UDE;
  if (count > 1U) {
    configure_dma(DMA_TRAIN_STOP, LL_DMAMUX1_REQ_TIM1_CH2, saw_next_arr,
                  &TIM1->ARR, count, table);
    TIM1->DIER |= TIM_DIER_CC2DE;
  }
  if (delay_ticks) {
    configure_dma(DMA_SAW_DWELL, LL_DMAMUX1_REQ_TIM1_CH3, saw_step_arr,
                  &TIM2->ARR, count, table);
    configure_dma(DMA_SAW_RESUME, LL_DMAMUX1_REQ_TIM1_CH4, &saw_normal_arr,
                  &TIM2->ARR, 1U, repeat);
    TIM1->DIER |= TIM_DIER_CC3DE | TIM_DIER_CC4DE;
  }

  board_freq_use_txdata_timer();
  LL_TIM_EnableCounter(TIM1);
  LL_TIM_EnableCounter(TIM2);
  return true;
}

bool board_timer_saw_has_error(void) {
  return board_timer_chirp_has_error() || (DMA2->HISR & DMA_SAW_ERRORS) != 0U;
}

bool board_timer_txdata_stop(void) {
  if (LL_APB2_GRP1_IsEnabledClock(LL_APB2_GRP1_PERIPH_TIM1)) {
    TIM1->DIER = 0U;
    LL_TIM_DisableCounter(TIM1);
  }
  LL_TIM_DisableDMAReq_UPDATE(TIM2);
  LL_TIM_DisableDMAReq_CC1(TIM2);
  LL_TIM_DisableDMAReq_CC2(TIM2);
  LL_TIM_DisableDMAReq_CC4(TIM2);
  LL_TIM_DisableDMAReq_CC3(TIM2);
  LL_TIM_DisableCounter(TIM2);
  board_freq_hold_txdata_low();
  board_freq_scope_trigger_low();
  LL_DMA_DisableStream(DMA2, DMA_TXDATA);
  LL_DMA_DisableStream(DMA2, DMA_ADC_START);
  LL_DMA_DisableStream(DMA2, DMA_TRAIN_STOP);
  LL_DMA_DisableStream(DMA2, DMA_SAW_DWELL);
  LL_DMA_DisableStream(DMA2, DMA_SAW_RESUME);

  uint32_t started = time_ms();
  while (LL_DMA_IsEnabledStream(DMA2, DMA_TXDATA) ||
         LL_DMA_IsEnabledStream(DMA2, DMA_ADC_START) ||
         LL_DMA_IsEnabledStream(DMA2, DMA_TRAIN_STOP) ||
         LL_DMA_IsEnabledStream(DMA2, DMA_SAW_DWELL) ||
         LL_DMA_IsEnabledStream(DMA2, DMA_SAW_RESUME)) {
    if (time_expired(started, 2U))
      return false;
  }
  /* An in-flight CH3 transfer may have written CEN during shutdown. */
  LL_TIM_DisableCounter(TIM2);
  /* A pending GPIO DMA write may have landed after the initial pin reset. */
  board_freq_scope_trigger_low();
  DMA2->LIFCR = DMA_TXDATA_ERRORS | DMA_LISR_TCIF3 | DMA_LISR_HTIF3;
  DMA2->HIFCR = DMA_ADC_START_ERRORS | DMA_HISR_TCIF4 | DMA_HISR_HTIF4 |
               DMA_TRAIN_STOP_ERRORS | DMA_HISR_TCIF5 | DMA_HISR_HTIF5 |
               DMA_SAW_ERRORS | DMA_HISR_TCIF6 | DMA_HISR_HTIF6 |
               DMA_HISR_TCIF7 | DMA_HISR_HTIF7;
  return true;
}
