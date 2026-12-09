#include "app/motion_usb.h"
#include "app/radar_run.h"
#include "app/scope_sweep.h"
#include "platform/debug_swo.h"
#include "services/recording.h"
#include "stm32h7xx.h"
#include "system/console.h"
#include "system/firmware.h"
#include "system/log.h"

int main(void) {
  if (!firmware_init()) {
    debug_swo_flush_bounded(10000U);
    for (;;)
      __WFI();
  }

#ifdef RADAR_LIVE_DISPLAY_AT_BOOT
  radar_live_config_t config = radar_live_defaults();
  const char *error = radar_live_start(&config);
  if (error)
    LOG_ERROR("Live display startup: %s", error);
#endif

  for (;;) {
    firmware_poll();
    console_poll();
    radar_run_poll();
    scope_sweep_poll();
    motion_usb_poll();
    recording_task();
  }
}
