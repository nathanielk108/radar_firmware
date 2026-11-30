#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define USB_CONFIGURED_CURRENT_MA 500U
/* Writes are atomic. One byte of the ring is reserved to distinguish full from empty. */
#define USB_CONSOLE_TX_CAPACITY 4096U

/* Foreground. Retry until the USB transceiver's 3.3 V supply is ready. */
bool usb_init(void);

bool usb_console_write_bytes(const char *data, size_t length);
uint32_t usb_console_read(char *buffer, uint32_t len);
bool usb_console_connected(void);
bool usb_configured_power_available(void);
/* Attach only while the board reports power at the native USB connector. */
void usb_task(bool vbus_present);
