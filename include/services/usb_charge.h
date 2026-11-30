#pragma once

#include "drivers/bq25883.h"

#include <stdbool.h>
#include <stdint.h>

#ifndef USB_CHARGE_MAX_INPUT_MA
#define USB_CHARGE_MAX_INPUT_MA 500U
#endif

typedef enum {
  USB_BATTERY_UNKNOWN,
  USB_BATTERY_ABSENT,
  USB_BATTERY_PRESENT
} usb_battery_presence_t;

typedef struct {
  bool ready;
  bool update_failed;
  bool cc_valid;
  uint16_t cc1_mv;
  uint16_t cc2_mv;
  uint16_t advertised_ma;
  uint16_t input_limit_ma;
  uint32_t adc_timeouts;
  uint32_t charge_starts;
  usb_battery_presence_t battery_presence;
} usb_charge_status_t;

void usb_charge_init(void);
/* At boot, while charging is inhibited, qualify an attached USB source
 * before applying the RF load. Returns immediately on battery power. */
void usb_charge_qualify_startup_source(void);
void usb_charge_task(void);
usb_charge_status_t usb_charge_status(void);
/* Qualified charger input or fresh physical VBUS evidence for USB attach.
 * This does not grant permission to draw charging current. */
bool usb_charge_connector_present(void);
/* A completed scan is available for 500 ms. The reported sample age is an
 * upper bound measured from the trigger, including the scan duration. */
bool usb_charge_get_snapshot(bq25883_snapshot_t *snapshot, uint32_t *age_ms);
