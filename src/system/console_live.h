#pragma once

#include <stdbool.h>
#include <stddef.h>

typedef void (*console_live_reply_t)(const char *format, ...);

void console_live_command(size_t argc, const char *const argv[], bool busy,
                          console_live_reply_t reply);
