#define CURL_DISABLE_TYPECHECK
#include <curl/curl.h>

void curl_easy_reset(CURL *easy)
{
    (void)easy;
}

#include <stdarg.h>
#include <stdlib.h>

/* Stands in for a station libcurl: reports C300X_TEST_CURL_RESULT from perform. */
static const char *const protocols[] = {"http", "https", NULL};
static curl_version_info_data info;
static struct curl_slist node;

CURLcode curl_global_init(long flags)
{
    (void)flags;
    return CURLE_OK;
}

curl_version_info_data *curl_version_info(CURLversion version)
{
    (void)version;
    info.version_num = 0x073a00;
    info.features = CURL_VERSION_SSL | CURL_VERSION_ASYNCHDNS;
    info.protocols = protocols;
    return &info;
}

CURL *curl_easy_init(void)
{
    return &info;
}

CURLcode curl_easy_setopt(CURL *easy, CURLoption option, ...)
{
    (void)easy;
    (void)option;
    return CURLE_OK;
}

CURLcode curl_easy_perform(CURL *easy)
{
    const char *value = getenv("C300X_TEST_CURL_RESULT");
    (void)easy;
    return (CURLcode)(value != NULL ? atoi(value) : 0);
}

CURLcode curl_easy_getinfo(CURL *easy, CURLINFO info_id, ...)
{
    va_list args;
    (void)easy;
    (void)info_id;
    va_start(args, info_id);
    *va_arg(args, long *) = 0;
    va_end(args);
    return CURLE_OK;
}

void curl_easy_cleanup(CURL *easy)
{
    (void)easy;
}

struct curl_slist *curl_slist_append(struct curl_slist *list, const char *value)
{
    (void)list;
    (void)value;
    return &node;
}

void curl_slist_free_all(struct curl_slist *list)
{
    (void)list;
}
