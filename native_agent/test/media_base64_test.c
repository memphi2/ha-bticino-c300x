/* What each mode of the one base64 decoder takes and refuses. */
#include "../src/media_base64.h"

#include <assert.h>
#include <string.h>

static void expect(enum c300x_base64_mode mode, const char *text, const char *want)
{
    unsigned char out[8];
    size_t len = 99;
    bool ok = c300x_media_base64_decode(mode, text, out, sizeof(out), &len);

    assert(ok == (want != NULL));
    assert(len == (want != NULL ? strlen(want) : 0));
    assert(want == NULL || memcmp(out, want, len) == 0);
}

int main(void)
{
    static const enum c300x_base64_mode modes[] = {C300X_BASE64_WHOLE, C300X_BASE64_FIELD, C300X_BASE64_LENIENT};
    unsigned char small[2];
    size_t len;

    for (size_t index = 0; index < 3; index++) {
        expect(modes[index], "QUJD", "ABC");
        expect(modes[index], "QUI=", "AB");
        expect(modes[index], "QQ==", "A");
        expect(modes[index], "QUJDQUI=", "ABCAB");
        /* No URL-safe alphabet, no other characters, no more than fits. */
        expect(modes[index], "QU-_", NULL);
        expect(modes[index], "QU.D", NULL);
        expect(modes[index], "QUJDQUJDQUJD", NULL);
        assert(!c300x_media_base64_decode(modes[index], "QUJD", small, sizeof(small), &len) && len == 0);
        assert(!c300x_media_base64_decode(modes[index], NULL, small, sizeof(small), &len));
    }
    /* Whole: nothing but groups of four with the padding at the end. */
    expect(C300X_BASE64_WHOLE, "", NULL);
    expect(C300X_BASE64_WHOLE, "QUI", NULL);
    expect(C300X_BASE64_WHOLE, "QQ==QUJD", NULL);
    expect(C300X_BASE64_WHOLE, "QUJD\n", NULL);
    expect(C300X_BASE64_WHOLE, "QUJD;QUJD", NULL);
    expect(C300X_BASE64_WHOLE, "QU JD", NULL);
    expect(C300X_BASE64_WHOLE, "Q===", NULL);
    expect(C300X_BASE64_WHOLE, "QQ=D", NULL);
    /* Field: ends at CR, LF, ';' or '|'; padded groups may follow each other. */
    expect(C300X_BASE64_FIELD, "", "");
    expect(C300X_BASE64_FIELD, "QUJD|2^20", "ABC");
    expect(C300X_BASE64_FIELD, "QUJD;x", "ABC");
    expect(C300X_BASE64_FIELD, "QUJD\r\nx", "ABC");
    expect(C300X_BASE64_FIELD, "QQ==QUJD", "AABC");
    expect(C300X_BASE64_FIELD, "QUI", NULL);
    expect(C300X_BASE64_FIELD, "QU JD", NULL);
    expect(C300X_BASE64_FIELD, "QQ=D", NULL);
    expect(C300X_BASE64_FIELD, "Q===", NULL);
    /* Lenient: white space skipped, end at the first '=', padding optional. */
    expect(C300X_BASE64_LENIENT, "", "");
    expect(C300X_BASE64_LENIENT, "QU JD\r\n", "ABC");
    expect(C300X_BASE64_LENIENT, "QUI", "AB");
    expect(C300X_BASE64_LENIENT, "QQ", "A");
    expect(C300X_BASE64_LENIENT, "Q", "");
    expect(C300X_BASE64_LENIENT, "QQ=.rest", "A");
    expect(C300X_BASE64_LENIENT, "QQ==QUJD", "A");
    expect(C300X_BASE64_LENIENT, "QUJD;", NULL);
    return 0;
}
