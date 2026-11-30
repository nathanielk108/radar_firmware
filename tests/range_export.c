/* Host regression: cc -std=c11 -Iinclude tests/range_export.c
 *   src/app/range_output.c src/services/recording.c -o range_output_test
 */
#include "app/range_output.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/recording.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint32_t now;
static bool tx_ready, connected = true, card_busy;
static char usb[USB_CONSOLE_TX_CAPACITY];
static uint8_t card[1024];
static size_t card_bytes;
static unsigned raw_writes, derived_writes;
static char active_file;

uint32_t time_ms(void) { return now; }
bool time_expired(uint32_t start, uint32_t duration) { return now - start >= duration; }
bool usb_console_connected(void) { return connected; }
bool usb_console_write_bytes(const char *data, size_t size) {
  assert(size < sizeof(usb));
  if (!tx_ready)
    return false;
  memcpy(usb, data, size);
  usb[size] = 0;
  return true;
}
bool chirp_capture_active(void) { return false; }
bool acquisition_active(void) { return false; }
bool storage_mounted(void) { return true; }
const char *storage_status_name(storage_status_t error) {
  (void)error;
  return "storage error";
}
storage_status_t storage_open(const char *path, storage_open_mode_t mode) {
  (void)mode;
  assert(!active_file);
  if (*path == 'L' && card_busy)
    return STORAGE_BUSY;
  active_file = *path;
  return STORAGE_OK;
}
storage_status_t storage_write(const void *data, size_t size) {
  assert(active_file && size <= sizeof(card));
  memcpy(card, data, size);
  card_bytes = size;
  if (active_file == 'C')
    ++raw_writes;
  else
    ++derived_writes;
  return STORAGE_OK;
}
storage_status_t storage_close(void) { active_file = 0; return STORAGE_OK; }

int main(void) {
  static int16_t a[128] = {-1234}, b[128] = {222};
  const chirp_capture_t capture = {
      .samples = {.a=a, .b=b, .count=128, .sequence=42, .first_sample_us=101},
      .sample_rate_hz=400000, .step_hz=767708, .step_rate_hz=800000,
      .sample_stride=128, .chirp_count=1, .timer_hz=240000000};
  range_process_result_t result = {
      .valid=true, .peak_bin=2, .peak_hz=6250, .distance_m=1.5f, .peak_dbfs=-20};
  range_output_reset();
  card_busy = true;
  assert(!range_output_frame(&capture, &result, RANGE_PRODUCT_ALL,
                             RANGE_PRODUCT_RAW | RANGE_PRODUCT_DISTANCE, true));
  assert(range_output_pending() && raw_writes == 1 && !derived_writes);
  assert(card_bytes == 568 && !memcmp(card, "RDR1", 4));
  assert(!memcmp(card + 56, a, sizeof(a)) && !memcmp(card + 312, b, sizeof(b)));

  /* The same raw file must not be written again when its companion retries. */
  card_busy = false;
  assert(!range_output_poll() && range_output_pending());
  assert(raw_writes == 1 && derived_writes == 1 && card_bytes == 64);
  assert(!memcmp(card, "RNG1", 4) && card[6] == RANGE_PRODUCT_DISTANCE && card[7] == 1);
  assert(!memcmp(card + 32, "C0000000.BIN", 12));
  /* Mutating the DSP and sample scratch cannot affect an already encoded USB frame. */
  result.peak_bin = 9;
  a[0] = 42;
  tx_ready = true;
  assert(!range_output_poll() && !range_output_pending());
  assert(strstr(usb, "# live1,42,101,52445231") == usb);
  assert(strstr(usb, ",524e473144010601") && strstr(usb, "\r\n"));
  printf("%s", usb); /* Consumable by the Python decoder for a cross-check. */
  range_output_status_t status = range_output_status();
  assert(status.usb_frames == 1 && status.sd_frames == 1 &&
         !strcmp(status.sd_path, "L0000000.RNG"));

  tx_ready = false;
  assert(!range_output_frame(&capture, &result, RANGE_PRODUCT_FFT, 0, false));
  now = 5000;
  assert(!strcmp(range_output_poll(), "USB transmit timeout") && !range_output_pending());
  assert(range_output_status().usb_dropped == 1);
  card_busy = true;
  assert(!range_output_frame(&capture, &result, 0, RANGE_PRODUCT_DISTANCE, false));
  now += 5000;
  assert(!strcmp(range_output_poll(), "SD busy timeout") && !range_output_pending());
  assert(range_output_status().sd_dropped == 1 && range_output_status().sd_error == STORAGE_BUSY);
  range_output_reset();
  connected = false;
  assert(!strcmp(range_output_frame(&capture, &result, RANGE_PRODUCT_RAW, 0, true), "USB disconnected"));
  assert(!range_output_pending() && range_output_status().usb_dropped == 1);
  return 0;
}
