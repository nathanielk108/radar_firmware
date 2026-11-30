#pragma once

#define CFG_TUSB_MCU OPT_MCU_STM32H7
#define CFG_TUSB_OS OPT_OS_NONE

#define CFG_TUSB_RHPORT0_MODE (OPT_MODE_DEVICE | OPT_MODE_FULL_SPEED)

#define CFG_TUD_ENDPOINT0_SIZE 64

#define CFG_TUD_CDC 1
#define CFG_TUD_MSC 0
#define CFG_TUD_HID 0
#define CFG_TUD_MIDI 0
#define CFG_TUD_VENDOR 0

#define CFG_TUD_CDC_RX_BUFSIZE 64
#define CFG_TUD_CDC_TX_BUFSIZE 64
/* R32/R33 put only 1.6 V on PA9 at 5 V VBUS. Supply presence is checked in
 * software before starting TinyUSB's device controller. */
#define CFG_TUD_VBUS_DETECT_HW 0

#define CFG_TUD_DWC2_DMA_ENABLE 0
