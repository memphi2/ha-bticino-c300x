#include "firewall_block.h"

#include <string.h>

#define C300X_BLOCK_MAX_WORDS 64
#define C300X_BLOCK_MAX_LOOPS 4
#define C300X_BLOCK_MAX_LOOP_WORDS 16

struct script_word {
    const char *text;
    size_t len;
};

struct loop_var {
    struct script_word name;
    struct script_word values[C300X_BLOCK_MAX_LOOP_WORDS];
    size_t count;
};

struct block_check {
    const char *tool;
    int after_block;
    int block_inserts;
    const unsigned *ports;
    size_t port_count;
    struct loop_var loops[C300X_BLOCK_MAX_LOOPS];
    size_t depth;
};

static int word_is(const struct script_word *word, const char *literal)
{
    return word->len == strlen(literal) && memcmp(word->text, literal, word->len) == 0;
}

static int word_starts(const struct script_word *word, const char *prefix)
{
    return word->len >= strlen(prefix) && memcmp(word->text, prefix, strlen(prefix)) == 0;
}

static int name_char(char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
}

/* Letters, digits and _ . / : , - !, or a whole $name: nothing the shell
 * expands otherwise, quotes, redirects or runs. */
static int word_plain(const struct script_word *word)
{
    size_t i = 0;

    if (word->len == 0) {
        return 0;
    }
    if (word->text[0] == '$') {
        for (i = 1; i < word->len && name_char(word->text[i]); i++) {
        }
        return i == word->len && word->len > 1;
    }
    for (; i < word->len; i++) {
        char c = word->text[i];

        if (!name_char(c) && c != '.' && c != '/' && c != ':' && c != ',' && c != '-' && c != '!') {
            return 0;
        }
    }
    return 1;
}

/* NAME=value, NAME="value" or NAME=$other as the only word. */
static int is_assignment(const struct script_word *words, size_t count)
{
    const char *eq;
    struct script_word value;

    if (count != 1 || (eq = memchr(words[0].text, '=', words[0].len)) == NULL || eq == words[0].text) {
        return 0;
    }
    for (const char *c = words[0].text; c < eq; c++) {
        if (!name_char(*c)) {
            return 0;
        }
    }
    value.text = eq + 1;
    value.len = words[0].len - (size_t)(value.text - words[0].text);
    if (value.len >= 2 && value.text[0] == '"' && value.text[value.len - 1] == '"') {
        value.text++;
        value.len -= 2;
    }
    return value.len == 0 || word_plain(&value);
}

/* for NAME in WORDS[; do]: 1 pushed, 0 not a for line, -1 unclassified. */
static int push_loop(struct block_check *check, const struct script_word *words, size_t count)
{
    struct loop_var *loop;
    size_t last = count;

    if (count < 3 || !word_is(&words[0], "for")) {
        return 0;
    }
    if (!word_is(&words[2], "in") || !word_plain(&words[1]) || words[1].text[0] == '$') {
        return -1;
    }
    if (word_is(&words[count - 1], "do")) {
        last = count - 1;
    }
    if (last - 3 > C300X_BLOCK_MAX_LOOP_WORDS || check->depth == C300X_BLOCK_MAX_LOOPS) {
        return -1;
    }
    loop = &check->loops[check->depth];
    loop->name = words[1];
    loop->count = 0;
    for (size_t i = 3; i < last; i++) {
        struct script_word value = words[i];

        /* "for i in 1 2; do": the ; ends the list. */
        if (last != count && i == last - 1 && value.len > 1 && value.text[value.len - 1] == ';') {
            value.len--;
        } else if (last != count && i == last - 1) {
            return -1;
        }
        if (!word_plain(&value)) {
            return -1;
        }
        loop->values[loop->count++] = value;
    }
    if (last != count && last == 3) {
        return -1;
    }
    check->depth++;
    return 1;
}

static const struct loop_var *loop_for(const struct block_check *check, const struct script_word *word)
{
    struct script_word name = {word->text + 1, word->len - 1};

    for (size_t i = check->depth; i > 0; i--) {
        if (check->loops[i - 1].name.len == name.len && memcmp(check->loops[i - 1].name.text, name.text, name.len) == 0) {
            return &check->loops[i - 1];
        }
    }
    return NULL;
}

/* Digits of a port, 0 to 65535; -1 if not. */
static long port_number(const char *text, size_t len)
{
    long value = 0;

    if (len == 0 || len > 5) {
        return -1;
    }
    for (size_t i = 0; i < len; i++) {
        if (text[i] < '0' || text[i] > '9') {
            return -1;
        }
        value = value * 10 + (text[i] - '0');
    }
    return value <= 65535 ? value : -1;
}

/* Ports like 21, 20:21 or 20,21,1000:2000 that leave every checked port out. */
static int ports_left_out(const struct block_check *check, const struct script_word *value)
{
    size_t start = 0;

    while (start <= value->len) {
        const char *item = value->text + start;
        const char *comma = memchr(item, ',', value->len - start);
        size_t item_len = comma != NULL ? (size_t)(comma - item) : value->len - start;
        const char *colon = memchr(item, ':', item_len);
        long low = port_number(item, colon != NULL ? (size_t)(colon - item) : item_len);
        long high = colon != NULL ? port_number(colon + 1, item_len - (size_t)(colon + 1 - item)) : low;

        if (low < 0 || high < 0) {
            return 0;
        }
        for (size_t i = 0; i < check->port_count; i++) {
            if ((long)check->ports[i] >= low && (long)check->ports[i] <= high) {
                return 0;
            }
        }
        start += item_len + 1;
    }
    return 1;
}

static int dports_left_out(const struct block_check *check, const struct script_word *value)
{
    const struct loop_var *loop;

    if (value->text[0] != '$') {
        return ports_left_out(check, value);
    }
    if ((loop = loop_for(check, value)) == NULL || loop->count == 0) {
        return 0;
    }
    for (size_t i = 0; i < loop->count; i++) {
        if (!ports_left_out(check, &loop->values[i])) {
            return 0;
        }
    }
    return 1;
}

/* Whether option value keeps the rule off the checked ports. */
static int narrows(const struct block_check *check, const struct script_word *option, const struct script_word *value)
{
    static const char *const other_protocols[] = {"icmp", "ipv6-icmp", "icmpv6", "igmp", "1", "2", "58"};

    if (word_is(option, "-p") || word_is(option, "--protocol")) {
        for (size_t i = 0; i < sizeof(other_protocols) / sizeof(other_protocols[0]); i++) {
            if (word_is(value, other_protocols[i])) {
                return 1;
            }
        }
        return 0;
    }
    if (word_is(option, "--dport") || word_is(option, "--destination-port") || word_is(option, "--dports")
        || word_is(option, "--destination-ports")) {
        return dports_left_out(check, value);
    }
    if (word_is(option, "--state") || word_is(option, "--ctstate")) {
        for (size_t i = 0; i + 3 <= value->len; i++) {
            if (memcmp(value->text + i, "NEW", 3) == 0) {
                return 0;
            }
        }
        return value->text[0] != '$' && value->text[0] != '!';
    }
    return word_is(option, "--icmp-type") || word_is(option, "--icmpv6-type");
}

/* An INPUT rule (words after the chain): 1 harmless, 0 drops the ports,
 * -1 unclassified. */
static int input_rule_reached(const struct block_check *check, const struct script_word *words, size_t count)
{
    const struct script_word *target = NULL;
    int narrowed = 0;
    int inverted = 0;

    for (size_t i = 0; i < count; i++) {
        const struct script_word *word = &words[i];

        if (word_is(word, "-j") || word_is(word, "--jump") || word_is(word, "-g") || word_is(word, "--goto")) {
            if (i + 1 >= count || target != NULL) {
                return -1;
            }
            target = &words[++i];
            continue;
        }
        if (word_starts(word, "-j") || word_starts(word, "--jump") || word_starts(word, "-g")
            || word_starts(word, "--goto")) {
            return -1;
        }
        if (word_is(word, "!")) {
            inverted = 1;
            continue;
        }
        if (word->text[0] == '-' && i + 1 < count && !inverted && narrows(check, word, &words[i + 1])) {
            narrowed = 1;
        }
        if (word->text[0] == '-') {
            inverted = 0;
        }
    }
    if (target == NULL || word_is(target, "ACCEPT") || word_is(target, "LOG") || narrowed) {
        return 1;
    }
    return word_is(target, "DROP") || word_is(target, "REJECT") ? 0 : -1;
}

/* One line outside the block: 1 harmless, 0 stops the ports ahead of the
 * block's rules, -1 unclassified. After the block only an insert lands
 * ahead of its rules, and a flush of INPUT removes them. */
static int line_reached(struct block_check *check, const struct script_word *words, size_t count)
{
    const struct script_word *command = count > 1 ? &words[1] : NULL;
    int loop;

    if (count == 0 || (count == 1 && word_is(&words[0], "do")) || is_assignment(words, count)) {
        return 1;
    }
    if (count == 1 && word_is(&words[0], "done")) {
        if (check->depth == 0) {
            return -1;
        }
        check->depth--;
        return 1;
    }
    if ((loop = push_loop(check, words, count)) != 0) {
        return loop;
    }
    if (command == NULL || !word_is(&words[0], check->tool)) {
        return -1;
    }
    for (size_t i = 1; i < count; i++) {
        if (!word_plain(&words[i])) {
            return -1;
        }
    }
    if (word_is(command, "-F") || word_is(command, "--flush")) {
        return !check->after_block || (count == 3 && words[2].text[0] != '$' && !word_is(&words[2], "INPUT")) ? 1 : -1;
    }
    if (word_is(command, "-Z") || word_is(command, "-X") || word_is(command, "-N") || word_is(command, "-P")
        || word_is(command, "--zero") || word_is(command, "--policy")) {
        /* A policy only applies after every rule. */
        return 1;
    }
    if (!word_is(command, "-A") && !word_is(command, "-I") && !word_is(command, "--append")
        && !word_is(command, "--insert")) {
        return -1;
    }
    if (count < 3 || words[2].text[0] == '$') {
        return -1;
    }
    /* Rules of FORWARD, OUTPUT or a chain of its own: a jump to the chain
     * is judged where INPUT makes it. */
    if (!word_is(&words[2], "INPUT")) {
        return 1;
    }
    if (check->after_block ? word_is(command, "-A") || word_is(command, "--append") : check->block_inserts) {
        return 1;
    }
    return input_rule_reached(check, words + 3, count - 3);
}

/* Offset of the line holding marker at its start, or len. */
static size_t marker_line(const char *content, size_t len, size_t from, const char *marker)
{
    size_t marker_len = strlen(marker);

    for (size_t i = from; marker_len > 0 && i + marker_len <= len; i++) {
        if (memcmp(content + i, marker, marker_len) == 0) {
            return i == 0 || content[i - 1] == '\n' ? i : len;
        }
    }
    return len;
}

static size_t trimmed_len(const char *line, size_t len)
{
    while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t' || line[len - 1] == '\r')) {
        len--;
    }
    return len;
}

static int shell_line(const char *line, size_t len)
{
    len = trimmed_len(line, len);
    return (len == 9 && memcmp(line, "#!/bin/sh", 9) == 0) || (len == 11 && memcmp(line, "#!/bin/bash", 11) == 0);
}

int c300x_firewall_block_reached(
    const char *content,
    size_t len,
    const char *begin_marker,
    const char *end_marker,
    const char *tool,
    int block_inserts,
    const unsigned *ports,
    size_t port_count
)
{
    struct block_check check;
    size_t begin;
    size_t end;
    size_t start = 0;
    int result = 1;

    if (content == NULL || memchr(content, '\0', len) != NULL) {
        return -1;
    }
    begin = marker_line(content, len, 0, begin_marker);
    end = begin < len ? marker_line(content, len, begin, end_marker) : len;
    if (begin >= len || end >= len) {
        return -1;
    }
    memset(&check, 0, sizeof(check));
    check.tool = tool;
    check.block_inserts = block_inserts;
    check.ports = ports;
    check.port_count = port_count;
    while (start < len) {
        const char *line = content + start;
        const char *newline = memchr(line, '\n', len - start);
        size_t line_len = newline != NULL ? (size_t)(newline - line) : len - start;
        struct script_word words[C300X_BLOCK_MAX_WORDS];
        size_t count = 0;
        size_t i = 0;
        int reached;

        if (start >= begin && start <= end) {
            /* A loop open across the block would run the block in it. */
            if (check.depth != 0) {
                return -1;
            }
            start += line_len + 1;
            continue;
        }
        check.after_block = start > end;
        if (start == 0 && line_len >= 2 && line[0] == '#' && line[1] == '!') {
            if (!shell_line(line, line_len)) {
                return -1;
            }
            start += line_len + 1;
            continue;
        }
        while (i < line_len) {
            while (i < line_len && (line[i] == ' ' || line[i] == '\t' || line[i] == '\r')) {
                i++;
            }
            if (i == line_len || (count == 0 && line[i] == '#')) {
                break;
            }
            if (count == C300X_BLOCK_MAX_WORDS) {
                return -1;
            }
            words[count].text = line + i;
            while (i < line_len && line[i] != ' ' && line[i] != '\t' && line[i] != '\r') {
                i++;
            }
            words[count].len = (size_t)(line + i - words[count].text);
            count++;
        }
        reached = line_reached(&check, words, count);
        if (reached < 0) {
            return -1;
        }
        if (reached == 0) {
            result = 0;
        }
        start += line_len + 1;
    }
    return check.depth == 0 ? result : -1;
}
