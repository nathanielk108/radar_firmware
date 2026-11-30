/* Native integration test, from the repository root in Bash:
 * dsp=vendor/CMSIS-DSP
 * tf=$dsp/Source/TransformFunctions
 * cc -std=c11 -O2 -D__GNUC_PYTHON__ -DDISABLEFLOAT16 -Iinclude \
 *   -I$dsp/Include -I$dsp/PrivateInclude tests/radar_live_session.c \
 *   src/app/{radar_run,range_process,range_output,range_view}.c \
 *   src/services/recording.c $tf/arm_{rfft_fast_f32,rfft_fast_init_f32}.c \
 *   $tf/arm_{cfft_f32,cfft_init_f32,cfft_radix8_f32,bitreversal2}.c \
 *   $dsp/Source/CommonTables/arm_{common_tables,const_structs}.c \
 *   -lm -o build/radar_live_session
 * ./build/radar_live_session
 */
#include "app/radar_run.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/display.h"
#include "services/recording.h"
#include "system/firmware.h"
#include "system/log.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

enum {
  FRAMES = 3,
  RAW_BYTES = RECORDING_HEADER_WORDS * 4 + 4 * RANGE_FFT_SAMPLES,
  DERIVED_BYTES = 44 + 20 + RANGE_FFT_BINS * 4
};
static const unsigned tone_bin[FRAMES] = {5, 10, 0};
static uint32_t now_ms = 20;
static unsigned arms, releases, cancels;
static bool reserved, pll, acquiring, panel, usb_room, sd_ready;
static int visible_row = -1;
static int16_t a[RANGE_FFT_SAMPLES], b[RANGE_FFT_SAMPLES];
static uint32_t first_sample_us;

uint32_t time_ms(void) { return now_ms; }
uint32_t time_us(void) { return now_ms * 1000; }
bool time_expired(uint32_t start, uint32_t period) {
  return now_ms - start >= period;
}
firmware_status_t firmware_status(void) {
  return (firmware_status_t){.radar_ready = true};
}
bool firmware_capture_reserve(void) {
  if (reserved)
    return false;
  return reserved = true;
}
void firmware_capture_release(void) {
  assert(reserved && !acquiring && !pll);
  reserved = false;
  ++releases;
}
bool firmware_waveform_active(void) { return false; }
bool firmware_gain_get(uint16_t *mv) {
  *mv = 1400;
  return true;
}
bool chirp_capture_active(void) { return acquiring; }
bool acquisition_active(void) { return acquiring; }
bool chirp_pll_owned(void) { return pll; }
void chirp_capture_release_run(void) {
  assert(!acquiring);
  pll = false;
}
acquisition_status_t chirp_capture_cancel(void) {
  assert(acquiring);
  acquiring = false;
  ++cancels;
  return ACQUISITION_OK;
}
acquisition_status_t chirp_capture_run_next(uint16_t count,
                                            uint32_t interval_us) {
  assert(count == 1 && interval_us == 0 && reserved && !acquiring);
  assert(!range_output_pending());
  acquiring = pll = true;
  first_sample_us = time_us();
  ++arms;
  /* Both the processor and the recorder borrow this same reusable DMA view.
   * The inactive channel has a strong tone even in the flat test frame. */
  unsigned bin = tone_bin[(arms - 1) % FRAMES];
  for (unsigned i = 0; i < RANGE_FFT_SAMPLES; ++i) {
    double phase = 6.283185307179586 * i / RANGE_FFT_SAMPLES;
    a[i] = (int16_t)lround(6000 * cos(phase * 8));
    b[i] = (int16_t)lround(123 + (bin ? 8000 * cos(phase * bin) : 0));
  }
  return ACQUISITION_OK;
}
acquisition_status_t chirp_capture_poll(chirp_capture_t *capture) {
  assert(acquiring);
  acquiring = false;
  *capture = (chirp_capture_t){.samples = {.a = a,
                                           .b = b,
                                           .count = RANGE_FFT_SAMPLES,
                                           .sequence = 100 + arms,
                                           .first_sample_us = first_sample_us,
                                           .sample_rate_hz = 400000,
                                           .timestamp_valid = true},
                               .sample_rate_hz = 400000,
                               .step_hz = 767708,
                               .step_rate_hz = 800000,
                               .chirp_count = 1,
                               .sample_stride = RANGE_FFT_SAMPLES,
                               .gain_mv = 1400};
  return ACQUISITION_OK;
}
bool chirp_capture_get_block(const chirp_capture_t *c, uint16_t index,
                             acquisition_block_t *block) {
  assert(index == 0);
  *block = c->samples;
  return true;
}
const char *acquisition_status_name(acquisition_status_t s) {
  (void)s;
  return "capture error";
}
void log_write(log_level_t level, const char *fmt, ...) {
  (void)level;
  (void)fmt;
}

bool display_enabled(void) { return panel; }
display_status_t display_enable(bool enabled) {
  assert(!acquiring);
  panel = enabled;
  visible_row = -1;
  return DISPLAY_OK;
}
display_status_t display_fill(uint16_t x, uint16_t y, uint16_t w, uint16_t h,
                              uint16_t color) {
  assert(panel && !acquiring && x == 0 && w == DISPLAY_WIDTH && h == 1);
  if (!color)
    assert((int)y == visible_row);
  visible_row = color ? (int)y : -1;
  return DISPLAY_OK;
}
const char *display_status_name(display_status_t s) {
  (void)s;
  return "display error";
}

static uint8_t raw[FRAMES][RAW_BYTES], derived[FRAMES][DERIVED_BYTES];
static char raw_path[FRAMES][13], usb_line[FRAMES][USB_CONSOLE_TX_CAPACITY];
static unsigned raw_count, derived_count, usb_count;
static enum { CLOSED, RAW, DERIVED } opened;

bool usb_console_connected(void) { return true; }
bool usb_console_write_bytes(const char *data, size_t length) {
  if (!usb_room)
    return false;
  assert(usb_count < FRAMES && length < sizeof(usb_line[0]));
  memcpy(usb_line[usb_count], data, length);
  usb_line[usb_count++][length] = '\0';
  return true;
}
bool storage_present(void) { return true; }
bool storage_mounted(void) { return true; }
const char *storage_status_name(storage_status_t s) {
  (void)s;
  return "storage error";
}
storage_status_t storage_open(const char *name, storage_open_mode_t mode) {
  assert(!acquiring && opened == CLOSED && strlen(name) == 12);
  if (!sd_ready)
    return STORAGE_BUSY;
  if (name[0] == 'C') {
    assert(mode == STORAGE_OPEN_NEW && raw_count < FRAMES);
    memcpy(raw_path[raw_count], name, 13);
    opened = RAW;
  } else {
    assert(name[0] == 'L' && derived_count < FRAMES);
    assert(mode == (derived_count ? STORAGE_OPEN_APPEND : STORAGE_OPEN_NEW));
    opened = DERIVED;
  }
  return STORAGE_OK;
}
storage_status_t storage_write(const void *data, size_t length) {
  if (opened == RAW) {
    assert(length == RAW_BYTES);
    memcpy(raw[raw_count++], data, length);
  } else {
    assert(opened == DERIVED && length == DERIVED_BYTES);
    memcpy(derived[derived_count++], data, length);
  }
  return STORAGE_OK;
}
storage_status_t storage_close(void) {
  assert(opened != CLOSED);
  opened = CLOSED;
  return STORAGE_OK;
}

static const char *check_hex(const char *src, const uint8_t *bytes, size_t n) {
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    assert(*src++ == hex[bytes[i] >> 4]);
    assert(*src++ == hex[bytes[i] & 15]);
  }
  return src;
}

static void verify_outputs(unsigned n, radar_live_status_t live) {
  assert(raw_count == n + 1 && derived_count == raw_count &&
         usb_count == raw_count);
  assert(!memcmp(raw[n], "RDR1", 4) && !memcmp(derived[n], "RNG1", 4));
  uint32_t sequence, timestamp, valid, bin;
  float meters;
  memcpy(&sequence, derived[n] + 8, 4);
  memcpy(&timestamp, derived[n] + 12, 4);
  memcpy(&valid, derived[n] + 44, 4);
  memcpy(&bin, derived[n] + 48, 4);
  memcpy(&meters, derived[n] + 56, 4);
  assert(live.sequence == sequence && timestamp == first_sample_us);
  assert(valid == (unsigned)live.valid && bin == tone_bin[n] &&
         meters == live.distance_m);
  assert(!memcmp(raw[n] + 8, &sequence, 4));
  assert(!memcmp(raw[n] + RECORDING_HEADER_WORDS * 4, a, sizeof(a)));
  assert(
      !memcmp(raw[n] + RECORDING_HEADER_WORDS * 4 + sizeof(a), b, sizeof(b)));
  assert(!memcmp(derived[n] + 32, raw_path[n], 12));
  char prefix[64];
  int length = snprintf(prefix, sizeof(prefix), "# live1,%lu,%lu,",
                        (unsigned long)sequence, (unsigned long)timestamp);
  assert(length > 0 && !strncmp(usb_line[n], prefix, (size_t)length));
  const char *p = check_hex(usb_line[n] + length, raw[n], RAW_BYTES);
  assert(*p++ == ',');
  p = check_hex(p, derived[n], 32);
  const uint8_t empty_name[12] = {0};
  p = check_hex(p, empty_name, 12);
  p = check_hex(p, derived[n] + 44, DERIVED_BYTES - 44);
  assert(!strcmp(p, "\r\n"));
}

int main(void) {
  radar_live_config_t cfg = {.near_m = 1,
                             .far_m = 10,
                             .display = true,
                             .channel_b = true,
                             .usb_products = RANGE_PRODUCT_ALL,
                             .sd_products = RANGE_PRODUCT_ALL};
  assert(!radar_live_start(&cfg) && panel && reserved);
  assert(radar_live_start(&cfg));
  assert(radar_run_start(NULL) == RADAR_RUN_START_BUSY);
  int old_row = DISPLAY_HEIGHT;
  for (unsigned n = 0; n < FRAMES; ++n) {
    usb_room = sd_ready = false;
    radar_run_poll();
    assert(arms == n + 1 && acquiring);
    radar_run_poll();
    radar_live_status_t live = radar_live_status();
    assert(live.active && live.frames == arms && !acquiring &&
           range_output_pending());
    if (tone_bin[n]) {
      float expected_m = (float)(299792458.0 * 3125.0 * tone_bin[n] /
                                 (2.0 * 767708.0 * 800000.0));
      assert(live.valid && fabsf(live.distance_m - expected_m) < 0.02f);
      int expected_y =
          (int)lroundf((10 - live.distance_m) * (DISPLAY_HEIGHT - 1) / 9);
      assert(visible_row == expected_y && visible_row < old_row);
      old_row = visible_row;
    } else {
      assert(!live.valid && visible_row == -1);
      radar_live_stop();
    }
    now_ms += 150;
    radar_run_poll();
    assert(arms == n + 1 && reserved && range_output_pending());
    usb_room = true;
    radar_run_poll();
    assert(usb_count == n + 1 && raw_count == n && reserved &&
           range_output_pending());
    sd_ready = true;
    radar_run_poll();
    assert(!range_output_pending() && arms == n + 1);
    verify_outputs(n, live);
  }
  radar_run_poll();
  assert(!radar_live_active() && !reserved && !panel && releases == 1 &&
         !cancels);
  range_output_status_t out = range_output_status();
  assert(out.usb_frames == FRAMES && out.sd_frames == FRAMES &&
         !out.usb_dropped && !out.sd_dropped);
  cfg.display = false;
  cfg.usb_products = cfg.sd_products = 0;
  assert(!radar_live_start(&cfg) && !panel);
  radar_run_poll();
  radar_live_stop();
  radar_run_poll();
  assert(!reserved && !acquiring && !pll && !panel && releases == 2 &&
         cancels == 1);
  return 0;
}
