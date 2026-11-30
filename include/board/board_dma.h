#pragma once

/* DMA2 streams 0-2 are owned by AD4683 acquisition. The timer board helper
 * uses streams 3-5 for capture timing and streams 3-7 for sawtooth playback.
 */
void board_dma_adc_init(void);
void board_dma_adc_enable_irqs(void);
