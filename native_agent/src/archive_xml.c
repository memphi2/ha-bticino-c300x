#include "archive_xml.h"

#include <dlfcn.h>
#include <string.h>

static int symbol(void *lib, const char *name, void *dest, size_t len)
{
    void *address = dlsym(lib, name);
    if (!address || len != sizeof(address)) return 0;
    memcpy(dest, &address, len);
    return 1;
}

/* All supported images ship the narrow-character Expat ABI. No DTD, entity
 * declarations, or NUL-bearing encodings are needed for the station archive. */
int c300x_archive_xml_with_text(const char *xml, int len, void *reader, archive_xml_start start,
                                archive_xml_end end, archive_xml_chars chars)
{
    if (len <= 0 || memchr(xml, 0, (size_t)len) || strstr(xml, "<!DOCTYPE")) return 0;
    void *lib = dlopen("libexpat.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return -1;
    void *(*create)(const char *);
    void (*destroy)(void *);
    void (*data)(void *, void *);
    void (*handlers)(void *, archive_xml_start, archive_xml_end);
    void (*text_handler)(void *, archive_xml_chars) = NULL;
    int (*run)(void *, const char *, int, int);
#define LOAD(name, dest) symbol(lib, "XML_" name, &dest, sizeof(dest))
    void *p = LOAD("ParserCreate", create) && LOAD("ParserFree", destroy) && LOAD("SetUserData", data)
        && LOAD("SetElementHandler", handlers) && (!chars || LOAD("SetCharacterDataHandler", text_handler))
        && LOAD("Parse", run) ? create("UTF-8") : NULL;
#undef LOAD
    int ok = -1;
    if (p) {
        data(p, reader);
        handlers(p, start, end);
        if (text_handler) text_handler(p, chars);
        ok = run(p, xml, len, 1) == 1;
        destroy(p);
    }
    dlclose(lib);
    return ok;
}

int c300x_archive_xml(const char *xml, int len, void *reader, archive_xml_start start, archive_xml_end end)
{
    return c300x_archive_xml_with_text(xml, len, reader, start, end, NULL);
}
