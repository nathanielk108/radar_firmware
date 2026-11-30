/* Host regression: cc -std=c11 -Iinclude tests/live_view_console.c
 * src/app/range_view.c src/system/console_live.c -lm -o live_view_console
 */
#include "../src/system/console_live.h"
#include "app/radar_run.h"
#include "app/range_view.h"
#include "services/display.h"

#include <assert.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static bool panel_on;
static unsigned fills;
static uint16_t last_row, last_height, last_color;
static radar_live_status_t live;
static unsigned starts;
static char response[512];

bool display_enabled(void) { return panel_on; }
display_status_t display_enable(bool on) {
  panel_on = on;
  return DISPLAY_OK;
}
const char *display_status_name(display_status_t status) {
  (void)status;
  return "display error";
}
display_status_t display_fill(uint16_t x, uint16_t y, uint16_t width,
                              uint16_t height, uint16_t color) {
  assert(panel_on && !x && width == DISPLAY_WIDTH && y < DISPLAY_HEIGHT);
  ++fills;
  last_row = y;
  last_height = height;
  last_color = color;
  return DISPLAY_OK;
}

static void test_view(void) {
  assert(range_view_start(1.0f, 1.0f));
  assert(!panel_on);
  assert(!range_view_start(1.0f, 10.0f));
  assert(panel_on && !fills);
  range_view_update(true, 1.0f);
  assert(fills == 1 && last_row == DISPLAY_HEIGHT - 1 && last_color);
  range_view_update(true, 1.001f);
  assert(fills == 1);
  range_view_update(true, 11.0f);
  assert(fills == 3 && last_row == 0 && last_height == 1 && last_color);
  range_view_update(false, 11.0f);
  assert(fills == 4 && !last_color);
  range_view_update(false, 0.0f);
  assert(fills == 4);
  range_view_stop();
  assert(!panel_on);

  /* A diagnostic session already powered the LCD on. Clear its pattern
   * once, erase our last line on stop, and restore its power state. */
  display_enable(true);
  assert(!range_view_start(1.0f, 10.0f));
  assert(fills == 5 && last_height == DISPLAY_HEIGHT && !last_color);
  range_view_update(true, 5.5f);
  assert(last_row == 160 && last_color);
  range_view_update(true, NAN);
  assert(last_row == 160 && !last_color);
  range_view_update(true, 6.0f);
  range_view_stop();
  assert(panel_on && !last_color);
}

const char *radar_live_start(const radar_live_config_t *config) {
  ++starts;
  live.config = *config;
  live.active = true;
  return NULL;
}
bool radar_live_active(void) { return live.active; }
void radar_live_stop(void) { live.active = false; }
radar_live_status_t radar_live_status(void) { return live; }
range_output_status_t range_output_status(void) {
  range_output_status_t out = {0};
  return out;
}
const char *storage_status_name(storage_status_t status) {
  (void)status;
  return "OK";
}
static void reply(const char *format, ...) {
  size_t used = strlen(response);
  va_list args;
  va_start(args, format);
  int n = vsnprintf(response + used, sizeof(response) - used, format, args);
  va_end(args);
  assert(n >= 0 && (size_t)n < sizeof(response) - used);
}

#define COMMAND(busy, ...)                                                     \
  do {                                                                         \
    const char *args[] = {__VA_ARGS__};                                        \
    response[0] = '\0';                                                        \
    console_live_command(sizeof(args) / sizeof(args[0]), args, busy, reply);   \
  } while (0)

static void test_console(void) {
  COMMAND(false, "start");
  assert(live.config.display && !live.config.channel_b &&
         !live.config.calibrate);
  assert(!live.config.usb_products && !live.config.sd_products);
  assert(live.config.near_m == 1.0f && live.config.far_m == 10.0f);
  COMMAND(true, "stop");
  assert(!live.active);
  COMMAND(true, "start");
  assert(starts == 1 && strstr(response, "busy"));
  COMMAND(false, "start", "usb=raw,fft,distance", "sd=fft,distance", "b",
          "near=0.5", "far=12.25", "headless", "calibrate");
  assert(starts == 2 && live.config.channel_b && !live.config.display);
  assert(live.config.calibrate && live.config.near_m == 0.5f &&
         live.config.far_m == 12.25f);
  assert(live.config.usb_products == RANGE_PRODUCT_ALL);
  assert(live.config.sd_products ==
         (RANGE_PRODUCT_FFT | RANGE_PRODUCT_DISTANCE));
  live.valid = true;
  live.distance_m = 1.234f;
  live.background_frames = 32;
  COMMAND(true, "status");
  assert(strstr(response, "distance_mm=1234") && strstr(response, "32/32"));
  COMMAND(true, "stop");
  COMMAND(false, "start", "usb=none", "sd=raw");
  assert(starts == 3 && !live.config.usb_products &&
         live.config.sd_products == RANGE_PRODUCT_RAW);
  COMMAND(false, "start", "a", "b");
  COMMAND(false, "start", "usb=fft,");
  COMMAND(false, "start", "usb=none,raw");
  COMMAND(false, "start", "sd=raw,raw");
  COMMAND(false, "start", "sd=");
  COMMAND(false, "start", "near=1.1", "far=1.1");
  COMMAND(false, "start", "near=-1");
  COMMAND(false, "start", "far=nan");
  COMMAND(false, "start", "near=abc");
  COMMAND(false, "start", "far=1e40");
  assert(starts == 3);
}

int main(void) {
  test_view();
  test_console();
  return 0;
}
