#pragma once

#include "app/range_process.h"
#include "services/chirp.h"
#include "services/storage.h"

#define RANGE_PRODUCT_RAW 1U
#define RANGE_PRODUCT_FFT 2U
#define RANGE_PRODUCT_DISTANCE 4U
#define RANGE_PRODUCT_ALL 7U

typedef struct {
  uint32_t usb_frames, usb_dropped;
  uint32_t sd_frames, sd_dropped;
  storage_status_t sd_error;
  char sd_path[13]; /* Derived record log for this session, if created. */
} range_output_status_t;

/* Foreground only, between acquisitions. Keep the raw sample view valid
 * until pending clears. Processing scratch can be reused immediately. */
void range_output_reset(void);
const char *range_output_frame(const chirp_capture_t *capture,
                               const range_process_result_t *result,
                               uint8_t usb_products, uint8_t sd_products,
                               bool channel_b);
bool range_output_pending(void);
const char *range_output_poll(void);
void range_output_cancel(void);
range_output_status_t range_output_status(void);
