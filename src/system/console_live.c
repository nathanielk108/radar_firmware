#include "console_live.h"

#include "app/radar_run.h"
#include "app/range_output.h"

#include <math.h>
#include <string.h>

static void usage(console_live_reply_t reply) {
  reply("live start [a|b] [near=meters] [far=meters] [headless] [calibrate] "
        "[usb=products] [sd=products] | live status | live stop");
  reply("Products: none or a comma-separated subset of raw,fft,distance. "
        "Defaults: channel A, 1-10 m, LCD on, exports off.");
  reply("With calibrate, keep the scene empty for the first %u chirps.",
        (unsigned)RADAR_LIVE_BACKGROUND_FRAMES);
}

static bool parse_meters(const char *text, float *meters) {
  /* Parse nonnegative decimal meters without newlib's floating-point I/O. */
  const char *p = text;
  bool have_digit = false;
  float value = 0.0f;
  while (*p >= '0' && *p <= '9') {
    value = value * 10.0f + (*p++ - '0');
    have_digit = true;
  }
  if (*p == '.') {
    ++p;
    float place = 0.1f;
    while (*p >= '0' && *p <= '9') {
      value += (*p++ - '0') * place;
      place *= 0.1f;
      have_digit = true;
    }
  }
  if (!have_digit || *p || !isfinite(value))
    return false;
  *meters = value;
  return true;
}

static bool parse_products(const char *text, uint8_t *mask) {
  uint8_t products = 0U;
  if (strcmp(text, "none")) {
    for (;;) {
      size_t n = strcspn(text, ",");
      uint8_t product;
      if (n == 3U && !strncmp(text, "raw", n))
        product = RANGE_PRODUCT_RAW;
      else if (n == 3U && !strncmp(text, "fft", n))
        product = RANGE_PRODUCT_FFT;
      else if (n == 8U && !strncmp(text, "distance", n))
        product = RANGE_PRODUCT_DISTANCE;
      else
        return false;
      if (products & product)
        return false;
      products |= product;
      if (!text[n])
        break;
      text += n + 1U;
    }
  }
  *mask = products;
  return true;
}

static bool parse_start(size_t argc, const char *const argv[],
                        radar_live_config_t *config) {
  enum option { CHANNEL, NEAR, FAR, DISPLAY, CALIBRATE, USB, SD };
  unsigned seen = 0U;
  for (size_t i = 1U; i < argc; ++i) {
    const char *arg = argv[i];
    enum option option;
    if (!strcmp(arg, "a") || !strcmp(arg, "b")) {
      option = CHANNEL;
      config->channel_b = arg[0] == 'b';
    } else if (!strcmp(arg, "headless")) {
      option = DISPLAY;
      config->display = false;
    } else if (!strcmp(arg, "calibrate")) {
      option = CALIBRATE;
      config->calibrate = true;
    } else if (!strncmp(arg, "near=", 5U) &&
               parse_meters(arg + 5, &config->near_m)) {
      option = NEAR;
    } else if (!strncmp(arg, "far=", 4U) &&
               parse_meters(arg + 4, &config->far_m)) {
      option = FAR;
    } else if (!strncmp(arg, "usb=", 4U) &&
               parse_products(arg + 4, &config->usb_products)) {
      option = USB;
    } else if (!strncmp(arg, "sd=", 3U) &&
               parse_products(arg + 3, &config->sd_products)) {
      option = SD;
    } else {
      return false;
    }
    unsigned bit = 1U << option;
    if (seen & bit)
      return false;
    seen |= bit;
  }
  return config->near_m < config->far_m;
}

static void show_status(console_live_reply_t reply) {
  radar_live_status_t live = radar_live_status();
  range_output_status_t out = range_output_status();
  reply("Live %s frames=%lu sequence=%lu channel=%c valid=%u lcd=%u error=%s",
        live.active ? "active" : "idle", (unsigned long)live.frames,
        (unsigned long)live.sequence, live.config.channel_b ? 'B' : 'A',
        (unsigned)live.valid, (unsigned)live.config.display,
        live.error ? live.error : "-");
  if (live.valid)
    reply("distance_mm=%lu", (unsigned long)(live.distance_m * 1000.0f + 0.5f));
  if (live.config.calibrate)
    reply("background_frames=%u/%u", (unsigned)live.background_frames,
          (unsigned)RADAR_LIVE_BACKGROUND_FRAMES);
  reply("usb_frames=%lu usb_dropped=%lu sd_frames=%lu sd_dropped=%lu "
        "sd_error=%s sd_file=%s",
        (unsigned long)out.usb_frames, (unsigned long)out.usb_dropped,
        (unsigned long)out.sd_frames, (unsigned long)out.sd_dropped,
        storage_status_name(out.sd_error), out.sd_path[0] ? out.sd_path : "-");
}

void console_live_command(size_t argc, const char *const argv[], bool busy,
                          console_live_reply_t reply) {
  if (!argc || (argc == 1U && !strcmp(argv[0], "status"))) {
    show_status(reply);
    return;
  }
  if (argc == 1U && !strcmp(argv[0], "stop")) {
    if (radar_live_active()) {
      radar_live_stop();
      reply("Live stop requested");
    } else {
      reply("Live idle");
    }
    return;
  }
  radar_live_config_t config = radar_live_defaults();
  if (strcmp(argv[0], "start") || !parse_start(argc, argv, &config)) {
    usage(reply);
    return;
  }
  if (busy) {
    reply("Live start: RADAR busy");
    return;
  }
  const char *error = radar_live_start(&config);
  if (error)
    reply("Live start: %s", error);
  else
    reply("Live started");
}
