#include "../backend/mat_usbasp_sck.h"
#include <assert.h>
#include <stdio.h>
typedef struct { int count, calls; unsigned char status, option; } fake;
static int send_sck(void *context, unsigned char option, unsigned char *status) {
    fake *f = context; ++f->calls; f->option = option; *status = f->status; return f->count;
}
int main(void) {
    int mode, count, status, resolved, expected, checks = 0;
    assert(mat_sck_parse("auto") == MAT_SCK_AUTO);
    assert(mat_sck_parse("software") == MAT_SCK_SOFTWARE);
    assert(mat_sck_parse("legacy") == MAT_SCK_LEGACY);
    assert(mat_sck_parse("AUTO") == -1);
    for (mode = 0; mode < 3; ++mode) for (count = -12; count <= 5; ++count)
        for (status = 0; status <= 255; ++status) {
            fake f = {count, 0, (unsigned char)status, 0};
            resolved = MAT_SCK_UNKNOWN;
            expected = mode == MAT_SCK_LEGACY ? MAT_SCK_FIXED :
                       count == 1 && status == 0 ? MAT_SCK_CONFIGURED :
                       mode == MAT_SCK_AUTO && (count == 0 || count == -9) ? MAT_SCK_FIXED : -1;
            assert(mat_sck_apply(mode, &resolved, 6, send_sck, &f) == expected);
            assert(f.calls == (mode == MAT_SCK_LEGACY ? 0 : 1));
            if (f.calls) assert(f.option == 6);
            ++checks;
        }
    { fake f = {0, 0, 0, 0}; resolved = MAT_SCK_CONFIGURED;
      assert(mat_sck_apply(MAT_SCK_AUTO, &resolved, 6, send_sck, &f) == -1); ++checks; }
    { fake f = {-7, 0, 0, 0}; resolved = MAT_SCK_FIXED;
      assert(mat_sck_apply(MAT_SCK_AUTO, &resolved, 6, send_sck, &f) == MAT_SCK_FIXED);
      assert(f.calls == 0); ++checks; }
    printf("PASS USBasp SCK: %d injected-transport cases; legacy sends no SETISPSCK; transport failures refused.\n", checks);
    return 0;
}
