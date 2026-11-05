#ifndef MAT_QUOTE_H
#define MAT_QUOTE_H
#include <stddef.h>
#include <wchar.h>
int mat_quote_argument(wchar_t *command, size_t capacity, size_t *used,
                       const wchar_t *argument);
#endif
