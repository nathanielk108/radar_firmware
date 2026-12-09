#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Foreground only. Each session is the sole consumer of both motion queues.
 * A zero duration pairs the session with a radar run which calls end().
 * For a timed session the first poll at the deadline freezes the actual end. */
bool motion_usb_begin(uint32_t duration_ms);
bool motion_usb_active(void);
void motion_usb_poll(void);

/* Freeze the acquisition boundary, then continue polling to drain the tail.
 * stop() marks a user-requested stop. Repeated calls preserve the original
 * boundary. Disconnect or abort discards outstanding exporter records. */
void motion_usb_end(void);
void motion_usb_stop(void);
void motion_usb_abort(void);
/* True after a complete transfer. Inspect per-sensor statistics for gaps. */
bool motion_usb_succeeded(void);
