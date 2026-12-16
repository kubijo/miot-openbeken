#pragma once

/* The host simulator provides a const-returning replacement for strcasestr.
 * Keep it separate from glibc's declaration without changing firmware sources.
 */
#include <string.h>
#define strcasestr obk_strcasestr
