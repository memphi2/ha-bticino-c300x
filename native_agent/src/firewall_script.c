#include "firewall_script.h"

#include <string.h>

/* The vendor commands have fewer than 30 words. */
#define C300X_SCRIPT_MAX_WORDS 64

struct script_word {
    const char *text;
    size_t len;
};

static int word_is(const struct script_word *word, const char *literal)
{
    const char *text = word->text;
    size_t len = word->len;

    if (len >= 2 && (text[0] == '"' || text[0] == '\'') && text[len - 1] == text[0]) {
        text++;
        len -= 2;
    }
    return strlen(literal) == len && memcmp(text, literal, len) == 0;
}

static int word_is_variable(const struct script_word *word)
{
    return memchr(word->text, '$', word->len) != NULL || memchr(word->text, '`', word->len) != NULL;
}

static int word_contains(const struct script_word *word, const char *needle)
{
    size_t needle_len = strlen(needle);

    for (size_t i = 0; i + needle_len <= word->len; i++) {
        if (memcmp(word->text + i, needle, needle_len) == 0) {
            return 1;
        }
    }
    return 0;
}

static int word_drops(const struct script_word *word)
{
    return word_is(word, "DROP") || word_is(word, "REJECT");
}

/* One shell command, split into words. */
static enum c300x_input_filter command_filter(const struct script_word *words, size_t count)
{
    const struct script_word *chain = NULL;
    const struct script_word *target = NULL;

    for (size_t i = 0; i < count; i++) {
        if (word_contains(&words[i], "tables-restore") || word_contains(&words[i], "tables-apply")) {
            return C300X_INPUT_FILTER_UNKNOWN;
        }
    }
    for (size_t i = 0; i + 1 < count; i++) {
        const struct script_word *word = &words[i];

        if (word_is(word, "-P") || word_is(word, "--policy")) {
            if (i + 2 >= count || (!word_is(&words[i + 1], "INPUT") && !word_is_variable(&words[i + 1]))) {
                continue;
            }
            if (word_drops(&words[i + 2])) {
                return C300X_INPUT_FILTER_ON;
            }
            if (word_is_variable(&words[i + 2])) {
                return C300X_INPUT_FILTER_UNKNOWN;
            }
        } else if (word_is(word, "-A") || word_is(word, "--append") || word_is(word, "-I")
                   || word_is(word, "--insert") || word_is(word, "-R") || word_is(word, "--replace")) {
            chain = &words[i + 1];
        } else if (word_is(word, "-j") || word_is(word, "--jump") || word_is(word, "-g")
                   || word_is(word, "--goto")) {
            target = &words[i + 1];
        }
    }
    if (chain == NULL || target == NULL || word_is(chain, "FORWARD") || word_is(chain, "OUTPUT")) {
        return C300X_INPUT_FILTER_OFF;
    }
    if (word_drops(target)) {
        return C300X_INPUT_FILTER_ON;
    }
    return word_is_variable(target) ? C300X_INPUT_FILTER_UNKNOWN : C300X_INPUT_FILTER_OFF;
}

static int ends_command(char c)
{
    return c == '\0' || c == '\n' || c == ';' || c == '&' || c == '|';
}

enum c300x_input_filter c300x_firewall_script_input(const char *content)
{
    struct script_word words[C300X_SCRIPT_MAX_WORDS];
    size_t count = 0;
    int too_long = 0;
    int unknown = 0;
    const char *p = content;

    if (content == NULL) {
        return C300X_INPUT_FILTER_UNKNOWN;
    }
    for (;;) {
        /* Blanks, and a backslash that continues the line. */
        while (*p == ' ' || *p == '\t' || *p == '\r' || (p[0] == '\\' && p[1] == '\n')) {
            p += *p == '\\' ? 2 : 1;
        }
        if (*p == '#') {
            while (*p != '\0' && *p != '\n') {
                p++;
            }
        }
        if (ends_command(*p)) {
            enum c300x_input_filter filter = too_long ? C300X_INPUT_FILTER_UNKNOWN : command_filter(words, count);

            if (filter == C300X_INPUT_FILTER_ON) {
                return C300X_INPUT_FILTER_ON;
            }
            unknown |= filter == C300X_INPUT_FILTER_UNKNOWN;
            count = 0;
            too_long = 0;
            if (*p == '\0') {
                break;
            }
            p++;
            continue;
        }
        if (count == C300X_SCRIPT_MAX_WORDS) {
            too_long = 1;
        } else {
            words[count].text = p;
        }
        while (!ends_command(*p) && *p != ' ' && *p != '\t' && *p != '\r'
               && !(p[0] == '\\' && p[1] == '\n')) {
            p++;
        }
        if (!too_long) {
            words[count].len = (size_t)(p - words[count].text);
            count++;
        }
    }
    return unknown ? C300X_INPUT_FILTER_UNKNOWN : C300X_INPUT_FILTER_OFF;
}
