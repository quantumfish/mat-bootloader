#include "quote.h"

/* Microsoft CRT quoting, not shell quoting. Output is for CreateProcessW.
 * This portable function is covered by native golden/round-trip tests. */
int mat_quote_argument(wchar_t *command, size_t capacity, size_t *used,
                       const wchar_t *argument)
{
    size_t slashes = 0;
    const wchar_t *p;
    if (!command || !used || !argument || !capacity || *used >= capacity) return 0;
#define ADD(ch) do { if (*used + 1u >= capacity) { command[*used] = 0; return 0; } command[(*used)++] = (ch); } while (0)
    if (*used) ADD(L' ');
    ADD(L'"');
    for (p = argument;; ++p) {
        if (*p == L'\\') { ++slashes; continue; }
        if (*p == L'"' || *p == 0) {
            while (slashes) { ADD(L'\\'); ADD(L'\\'); --slashes; }
            if (!*p) break;
            ADD(L'\\'); ADD(L'"');
        } else {
            while (slashes) { ADD(L'\\'); --slashes; }
            ADD(*p);
        }
    }
    ADD(L'"'); command[*used] = 0;
#undef ADD
    return 1;
}
