#pragma once

#include <stddef.h>

typedef void (*console_pll_reply_t)(const char *format, ...);

void console_pll_command(size_t argc, const char *const argv[],
                         console_pll_reply_t reply);
