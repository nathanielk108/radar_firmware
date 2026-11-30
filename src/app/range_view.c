#include "app/range_view.h"
#include "services/display.h"

#include <math.h>
#include <stddef.h>

static float near_limit_m, far_limit_m;
static int visible_row = -1;
static bool active, enabled_by_view;

const char *range_view_start(float near_m, float far_m) {
  if (active || !isfinite(near_m) || !isfinite(far_m) || near_m < 0.0f ||
      far_m <= near_m)
    return "Invalid range view settings";

  bool panel_was_on = display_enabled();
  /* Enabling the panel already clears it. Clear any previous test pattern
   * explicitly if it was on when the operator started the session. */
  display_status_t status =
      panel_was_on ? display_fill(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, 0)
                   : display_enable(true);
  if (status != DISPLAY_OK)
    return display_status_name(status);
  enabled_by_view = !panel_was_on;
  near_limit_m = near_m;
  far_limit_m = far_m;
  visible_row = -1;
  active = true;
  return NULL;
}

void range_view_update(bool valid, float distance_m) {
  if (!active)
    return;
  int row = -1;
  if (valid && isfinite(distance_m)) {
    float distance = fminf(fmaxf(distance_m, near_limit_m), far_limit_m);
    float fraction = (far_limit_m - distance) / (far_limit_m - near_limit_m);
    row = (int)(fraction * (DISPLAY_HEIGHT - 1U) + 0.5f);
  }
  if (row == visible_row)
    return;
  if (visible_row >= 0)
    (void)display_fill(0, (uint16_t)visible_row, DISPLAY_WIDTH, 1U, 0);
  if (row >= 0)
    (void)display_fill(0, (uint16_t)row, DISPLAY_WIDTH, 1U, 0xFFFFU);
  visible_row = row;
}

void range_view_stop(void) {
  if (!active)
    return;
  if (enabled_by_view)
    (void)display_enable(false);
  else
    range_view_update(false, 0.0f);
  active = false;
}
