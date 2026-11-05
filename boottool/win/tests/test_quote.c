#include "quote.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

static unsigned checks;
static void check(int condition)
{
    ++checks;
    if (!condition) { fprintf(stderr, "FAIL quoting check %u\n", checks); exit(1); }
}

/* Independent decoder for one always-quoted CRT argument. */
static int decode(const wchar_t *input, wchar_t *output)
{
    const wchar_t *p = input;
    size_t n = 0;
    int quoted = 0;
    while (*p) {
        size_t slashes = 0;
        while (*p == L'\\') { ++slashes; ++p; }
        if (*p == L'"') {
            size_t i;
            for (i = 0; i < slashes / 2u; ++i) output[n++] = L'\\';
            if (slashes & 1u) output[n++] = L'"';
            else quoted = !quoted;
            ++p;
        } else {
            size_t i;
            for (i = 0; i < slashes; ++i) output[n++] = L'\\';
            if (!*p) break;
            if (!quoted && (*p == L' ' || *p == L'\t')) return 0;
            output[n++] = *p++;
        }
    }
    output[n] = 0;
    return !quoted;
}

int main(void)
{
    static const struct { const wchar_t *arg, *expected; } golden[] = {
        { L"", L"\"\"" },
        { L"abc", L"\"abc\"" },
        { L"a b", L"\"a b\"" },
        { L"a\tb", L"\"a\tb\"" },
        { L"a\"b", L"\"a\\\"b\"" },
        { L"C:\\path\\", L"\"C:\\path\\\\\"" },
        { L"Конфиг 文件", L"\"Конфиг 文件\"" }
    };
    wchar_t output[1024], decoded[512], input[200];
    size_t i, used;
    uint32_t random = 0x6ac45u;
    for (i = 0; i < sizeof(golden) / sizeof(golden[0]); ++i) {
        used = 0; output[0] = 0;
        check(mat_quote_argument(output, 1024, &used, golden[i].arg));
        check(!wcscmp(output, golden[i].expected));
        check(used == wcslen(output));
        check(decode(output, decoded) && !wcscmp(decoded, golden[i].arg));
    }
    used = 0; output[0] = 0;
    check(mat_quote_argument(output, 1024, &used, L"alpha"));
    check(mat_quote_argument(output, 1024, &used, L"two words"));
    check(!wcscmp(output, L"\"alpha\" \"two words\""));
    for (i = 0; i < 10000u; ++i) {
        static const wchar_t alphabet[] = L"abc\\\" \tЖ中";
        size_t j, length = i % 199u;
        for (j = 0; j < length; ++j) {
            random = random * 1664525u + 1013904223u;
            input[j] = alphabet[random % (sizeof(alphabet) / sizeof(alphabet[0]) - 1u)];
        }
        input[length] = 0; used = 0;
        check(mat_quote_argument(output, 1024, &used, input));
        check(decode(output, decoded) && !wcscmp(input, decoded));
    }
    for (i = 0; i < 12u; ++i) {
        wchar_t small[20]; size_t n = 0;
        size_t j;
        for (j = 0; j < 20u; ++j) small[j] = 0x1234;
        check(!mat_quote_argument(small, i, &n, L"a long argument"));
        check(small[i] == 0x1234); /* no write outside the advertised capacity */
    }
    printf("PASS: %u native command-line quoting checks; not a Windows runtime test\n", checks);
    return 0;
}
