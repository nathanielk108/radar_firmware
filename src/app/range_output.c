#include "app/range_output.h"

#include "platform/time.h"
#include "platform/usb.h"
#include "services/recording.h"

#include <stdio.h>
#include <string.h>

/* RNG1 wire layout, little endian. Optional distance precedes optional FFT. */
typedef struct {
  char magic[4];
  uint16_t bytes;
  uint8_t products;
  uint8_t channel;
  uint32_t sequence, first_sample_us, sample_rate_hz, step_hz, step_rate_hz;
  uint16_t fft_length, bin_count;
  char raw_filename[12]; /* 8.3 name without terminator, zero when absent. */
} range_header_t;

typedef struct {
  uint32_t valid, peak_bin;
  float peak_hz, distance_m, peak_dbfs;
} distance_record_t;

_Static_assert(sizeof(range_header_t) == 44U && sizeof(distance_record_t) == 20U,
               "RNG1 layout must match range_data.py");
#define DERIVED_PRODUCTS (RANGE_PRODUCT_FFT | RANGE_PRODUCT_DISTANCE)
#define DERIVED_BYTES (sizeof(range_header_t) + sizeof(distance_record_t) + \
                       RANGE_FFT_BINS * sizeof(float))
#define RAW_BYTES (RECORDING_HEADER_WORDS * sizeof(uint32_t) + \
                   2U * RANGE_FFT_SAMPLES * sizeof(int16_t))
/* A complete line is enqueued atomically, allowing console traffic between frames. */
#define USB_LINE_BYTES (40U + 2U * (DERIVED_BYTES + RAW_BYTES))
_Static_assert(USB_LINE_BYTES < USB_CONSOLE_TX_CAPACITY, "USB frame too large");

static range_output_status_t status;
static uint32_t next_log;
static char usb_line[USB_LINE_BYTES];
static size_t usb_length;
static uint32_t usb_started_ms;
static chirp_capture_t sd_capture;
static uint8_t sd_remaining;
static uint32_t sd_started_ms;
static uint8_t sd_derived[DERIVED_BYTES];
static size_t sd_length;
static char raw_name[RECORDING_FILENAME_BYTES];

static size_t encode_derived(uint8_t *out, const chirp_capture_t *capture,
                             const range_process_result_t *result,
                             uint8_t products, bool channel_b) {
  products &= DERIVED_PRODUCTS;
  if (!products)
    return 0U;
  size_t size = sizeof(range_header_t);
  if (products & RANGE_PRODUCT_DISTANCE) {
    const distance_record_t distance = {
        .valid = result->valid, .peak_bin = result->peak_bin,
        .peak_hz = result->peak_hz, .distance_m = result->distance_m,
        .peak_dbfs = result->peak_dbfs};
    memcpy(out + size, &distance, sizeof(distance));
    size += sizeof(distance);
  }
  if (products & RANGE_PRODUCT_FFT) {
    memcpy(out + size, result->spectrum_dbfs, sizeof(result->spectrum_dbfs));
    size += sizeof(result->spectrum_dbfs);
  }
  const range_header_t header = {
      .magic = {'R','N','G','1'}, .bytes = (uint16_t)size,
      .products = products, .channel = channel_b,
      .sequence = capture->samples.sequence,
      .first_sample_us = capture->samples.first_sample_us,
      .sample_rate_hz = capture->sample_rate_hz,
      .step_hz = capture->step_hz, .step_rate_hz = capture->step_rate_hz,
      .fft_length = RANGE_FFT_SAMPLES,
      .bin_count = products & RANGE_PRODUCT_FFT ? RANGE_FFT_BINS : 0U};
  memcpy(out, &header, sizeof(header));
  return size;
}

static char *append_hex(char *dst, const void *data, size_t bytes) {
  static const char alphabet[] = "0123456789abcdef";
  const uint8_t *src = data;
  for (size_t i = 0; i < bytes; ++i) {
    *dst++ = alphabet[src[i] >> 4];
    *dst++ = alphabet[src[i] & 15U];
  }
  return dst;
}

static size_t encode_usb(const chirp_capture_t *capture, uint8_t products,
                         const uint8_t *derived, size_t derived_bytes) {
  int prefix = snprintf(usb_line, sizeof(usb_line), "# live1,%lu,%lu,",
                        (unsigned long)capture->samples.sequence,
                        (unsigned long)capture->samples.first_sample_us);
  char *p = usb_line + prefix;
  if (products & RANGE_PRODUCT_RAW) {
    uint32_t header[RECORDING_HEADER_WORDS];
    recording_encode_header(capture, header);
    p = append_hex(p, header, sizeof(header));
    size_t bytes = capture->samples.count * sizeof(int16_t);
    p = append_hex(p, capture->samples.a, bytes);
    p = append_hex(p, capture->samples.b, bytes);
  }
  *p++ = ',';
  p = append_hex(p, derived, derived_bytes);
  *p++ = '\r';
  *p++ = '\n';
  return (size_t)(p - usb_line);
}

static storage_status_t append_derived(void) {
  char path[sizeof(status.sd_path)];
  storage_status_t result;
  if (status.sd_path[0]) {
    result = storage_open(status.sd_path, STORAGE_OPEN_APPEND);
  } else {
    (void)snprintf(path, sizeof(path), "L%07lu.RNG", (unsigned long)next_log);
    result = storage_open(path, STORAGE_OPEN_NEW);
    if (result == STORAGE_OK || result == STORAGE_EXISTS)
      next_log = (next_log + 1U) % 10000000U;
    if (result == STORAGE_EXISTS)
      return STORAGE_BUSY;
    if (result == STORAGE_OK)
      memcpy(status.sd_path, path, sizeof(path));
  }
  if (result != STORAGE_OK)
    return result;
  result = storage_write(sd_derived, sd_length);
  storage_status_t close = storage_close();
  return result == STORAGE_OK ? close : result;
}

bool range_output_pending(void) { return usb_length || sd_remaining; }

void range_output_cancel(void) {
  if (usb_length)
    ++status.usb_dropped;
  if (sd_remaining)
    ++status.sd_dropped;
  usb_length = sd_remaining = 0U;
}

void range_output_reset(void) {
  range_output_cancel();
  status = (range_output_status_t){0};
}

range_output_status_t range_output_status(void) { return status; }

const char *range_output_poll(void) {
  if (usb_length) {
    if (!usb_console_connected()) {
      range_output_cancel();
      return "USB disconnected";
    }
    if (usb_console_write_bytes(usb_line, usb_length)) {
      ++status.usb_frames;
      usb_length = 0U;
    } else if (time_expired(usb_started_ms, 5000U)) {
      range_output_cancel();
      return "USB transmit timeout";
    }
  }
  if (!sd_remaining)
    return NULL;
  storage_status_t result = STORAGE_OK;
  if (sd_remaining & RANGE_PRODUCT_RAW) {
    result = recording_save_capture(&sd_capture, raw_name);
    if (result == STORAGE_OK) {
      sd_remaining &= ~RANGE_PRODUCT_RAW;
      if (sd_remaining) {
        memcpy(sd_derived + offsetof(range_header_t, raw_filename), raw_name, 12U);
        sd_started_ms = time_ms();
      }
    }
  }
  if (result == STORAGE_OK && (sd_remaining & DERIVED_PRODUCTS))
    result = append_derived();
  if (result == STORAGE_BUSY) {
    if (!time_expired(sd_started_ms, 5000U))
      return NULL;
    status.sd_error = result;
    range_output_cancel();
    return "SD busy timeout";
  }
  if (result != STORAGE_OK) {
    status.sd_error = result;
    range_output_cancel();
    return storage_status_name(result);
  }
  sd_remaining = 0U;
  ++status.sd_frames;
  return NULL;
}

const char *range_output_frame(const chirp_capture_t *capture,
                               const range_process_result_t *result,
                               uint8_t usb_products, uint8_t sd_products,
                               bool channel_b) {
  if (range_output_pending())
    return "previous output pending";
  if (!usb_products && !sd_products)
    return NULL;
  if (!capture || !result || capture->chirp_count != 1U ||
      capture->samples.count != RANGE_FFT_SAMPLES ||
      !capture->samples.a || !capture->samples.b ||
      ((usb_products | sd_products) & ~RANGE_PRODUCT_ALL))
    return "invalid range frame";
  if (usb_products) {
    size_t bytes = encode_derived(sd_derived, capture, result, usb_products,
                                  channel_b);
    usb_length = encode_usb(capture, usb_products, sd_derived, bytes);
    usb_started_ms = time_ms();
  }
  if (sd_products) {
    sd_capture = *capture;
    sd_length = encode_derived(sd_derived, capture, result, sd_products, channel_b);
    sd_remaining = sd_products;
    sd_started_ms = time_ms();
  }
  return range_output_poll();
}
