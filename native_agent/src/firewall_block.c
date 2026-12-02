#include "firewall_block.h"

#include <string.h>

#define C300X_BLOCK_MAX_WORDS 64
#define C300X_BLOCK_MAX_NAMES 8
#define C300X_BLOCK_MAX_VALUES 16
#define C300X_BLOCK_MAX_LOOPS 4

struct script_word {
    const char *text;
    size_t len;
};

/* A variable the script sets: by an assignment, or as the variable of an
 * open for loop (then any of its values). */
struct known_name {
    struct script_word name;
    struct script_word values[C300X_BLOCK_MAX_VALUES];
    size_t count;
    int loop;
};

struct block_check {
    const char *tool;
    int after_block;
    const unsigned *ports;
    size_t port_count;
    struct known_name names[C300X_BLOCK_MAX_NAMES];
    size_t name_count;
    size_t loops[C300X_BLOCK_MAX_LOOPS];
    int awaits_do[C300X_BLOCK_MAX_LOOPS];
    size_t body[C300X_BLOCK_MAX_LOOPS];
    size_t depth;
};

/* Where the block's lines stand in the sequence the agent writes. */
enum block_stage {
    BLOCK_HEAD,
    BLOCK_GUARDS,
    BLOCK_RULE,
    BLOCK_RULE_END,
    BLOCK_DONE,
};

struct block_state {
    enum block_stage stage;
    const char *rule;
    size_t rule_len;
    size_t guards;
};

static int word_is(const struct script_word *word, const char *literal)
{
    return word->len == strlen(literal) && memcmp(word->text, literal, word->len) == 0;
}

static int word_in(const struct script_word *word, const char *const *list, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        if (word_is(word, list[i])) {
            return 1;
        }
    }
    return 0;
}

#define WORD_IN(word, list) word_in((word), (list), sizeof(list) / sizeof((list)[0]))

static int name_char(char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
}

/* Letters, digits and _ . / : , - ! only: nothing the shell expands,
 * splits, quotes, redirects or runs. */
static int word_literal(const struct script_word *word)
{
    if (word->len == 0) {
        return 0;
    }
    for (size_t i = 0; i < word->len; i++) {
        char c = word->text[i];

        if (!name_char(c) && c != '.' && c != '/' && c != ':' && c != ',' && c != '-' && c != '!') {
            return 0;
        }
    }
    return 1;
}

static int word_is_name(const struct script_word *word)
{
    if (word->len == 0 || (word->text[0] >= '0' && word->text[0] <= '9')) {
        return 0;
    }
    for (size_t i = 0; i < word->len; i++) {
        if (!name_char(word->text[i])) {
            return 0;
        }
    }
    return 1;
}

static struct known_name *known(struct block_check *check, const char *name, size_t len)
{
    for (size_t i = check->name_count; i > 0; i--) {
        struct known_name *entry = &check->names[i - 1];

        if (entry->name.len == len && memcmp(entry->name.text, name, len) == 0) {
            return entry;
        }
    }
    return NULL;
}

/* The values a word stands for: itself, or those of a known $name.
 * 0 when it is neither. */
static int word_values(
    struct block_check *check,
    const struct script_word *word,
    const struct script_word **values,
    size_t *count
)
{
    const struct known_name *entry;

    if (word->len > 1 && word->text[0] == '$') {
        struct script_word name = {word->text + 1, word->len - 1};

        if (!word_is_name(&name) || (entry = known(check, name.text, name.len)) == NULL) {
            return 0;
        }
        *values = entry->values;
        *count = entry->count;
        return 1;
    }
    if (!word_literal(word)) {
        return 0;
    }
    *values = word;
    *count = 1;
    return 1;
}

/* Adds the values of word to entry; 0 when they do not fit or are not plain. */
static int add_values(struct block_check *check, struct known_name *entry, const struct script_word *word)
{
    const struct script_word *values;
    size_t count;

    if (!word_values(check, word, &values, &count) || entry->count + count > C300X_BLOCK_MAX_VALUES) {
        return 0;
    }
    for (size_t i = 0; i < count; i++) {
        entry->values[entry->count++] = values[i];
    }
    return 1;
}

/* Names a script may set: with a lowercase letter, which no shell and no
 * iptables library reads (PATH, IFS, XTABLES_LIBDIR are upper case), or
 * the ones the stock 3.0.6 script sets. */
static int name_allowed(const struct script_word *name)
{
    static const char *const stock_names[] = {"LO", "INTERFACES", "TRUSTED_IFACE"};

    if (!word_is_name(name)) {
        return 0;
    }
    for (size_t i = 0; i < name->len; i++) {
        if (name->text[i] >= 'a' && name->text[i] <= 'z') {
            return 1;
        }
    }
    return WORD_IN(name, stock_names);
}

/* NAME=value at the top level, NAME allowed. 1 recorded, 0 not an
 * assignment, -1 unclassified. */
static int assignment(struct block_check *check, const struct script_word *words, size_t count)
{
    struct script_word name;
    struct script_word value;
    struct known_name *entry;
    const char *eq;

    if (count == 0 || (eq = memchr(words[0].text, '=', words[0].len)) == NULL) {
        return 0;
    }
    name.text = words[0].text;
    name.len = (size_t)(eq - words[0].text);
    value.text = eq + 1;
    value.len = words[0].len - name.len - 1;
    if (count != 1 || check->depth != 0 || !name_allowed(&name)) {
        return -1;
    }
    if (value.len >= 2 && value.text[0] == '"' && value.text[value.len - 1] == '"') {
        value.text++;
        value.len -= 2;
    }
    entry = known(check, name.text, name.len);
    if (entry == NULL) {
        if (check->name_count == C300X_BLOCK_MAX_NAMES) {
            return -1;
        }
        entry = &check->names[check->name_count++];
        entry->name = name;
        entry->loop = 0;
    }
    entry->count = 0;
    /* Assigning nothing leaves an empty word list. */
    return value.len == 0 || add_values(check, entry, &value) ? 1 : -1;
}

/* for NAME in WORDS[; do]: 1 opened, 0 not a for line, -1 unclassified. */
static int open_loop(struct block_check *check, const struct script_word *words, size_t count)
{
    struct known_name *entry;
    size_t last = count;

    if (count == 0 || !word_is(&words[0], "for")) {
        return 0;
    }
    if (count < 3 || !word_is(&words[2], "in") || !name_allowed(&words[1])
        || known(check, words[1].text, words[1].len) != NULL || check->depth == C300X_BLOCK_MAX_LOOPS
        || check->name_count == C300X_BLOCK_MAX_NAMES) {
        return -1;
    }
    if (word_is(&words[count - 1], "do")) {
        last = count - 1;
        /* "for i in 1 2; do": the ; ends the list. */
        if (last <= 3 || words[last - 1].len < 2 || words[last - 1].text[words[last - 1].len - 1] != ';') {
            return -1;
        }
    }
    entry = &check->names[check->name_count];
    entry->name = words[1];
    entry->count = 0;
    entry->loop = 1;
    for (size_t i = 3; i < last; i++) {
        struct script_word value = words[i];

        if (i == last - 1 && last != count) {
            value.len--;
        }
        if (!add_values(check, entry, &value)) {
            return -1;
        }
    }
    check->loops[check->depth] = check->name_count++;
    /* Without "; do" the next command line must be "do". */
    check->awaits_do[check->depth] = last == count;
    check->body[check->depth] = 0;
    check->depth++;
    return 1;
}

static int close_loop(struct block_check *check)
{
    /* An empty loop body is a syntax error: the shell stops there. */
    if (check->depth == 0 || check->body[check->depth - 1] == 0) {
        return -1;
    }
    /* The variable keeps its last value, which is not followed. */
    check->name_count = check->loops[--check->depth];
    return 1;
}

/* Digits of a port without a leading zero (iptables reads 010 as 8),
 * 0 to 65535; -1 if not. */
static long port_number(const char *text, size_t len)
{
    long value = 0;

    if (len == 0 || len > 5 || (len > 1 && text[0] == '0')) {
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

/* Only INVALID, written as iptables prints it (it also takes abbreviations
 * and any case, which do not count). Dropping ESTABLISHED or RELATED cuts a
 * connection after its first packet. */
static int states_left_out(const struct script_word *value)
{
    static const char *const states[] = {"INVALID"};
    size_t start = 0;

    while (start <= value->len) {
        const char *comma = memchr(value->text + start, ',', value->len - start);
        struct script_word item = {value->text + start, comma != NULL ? (size_t)(comma - value->text) - start : value->len - start};

        if (!WORD_IN(&item, states)) {
            return 0;
        }
        start += item.len + 1;
    }
    return 1;
}

/* Whether every value of an option keeps the rule off the checked ports. */
static int narrows(struct block_check *check, const struct script_word *option, const struct script_word *word)
{
    static const char *const protocols[] = {"icmp", "ipv6-icmp", "icmpv6", "igmp", "1", "2", "58"};
    static const char *const port_options[] = {
        "--dport", "--destination-port", "--dports", "--destination-ports",
    };
    const struct script_word *values;
    size_t count;
    int port_option = WORD_IN(option, port_options);
    int state_option = word_is(option, "--state") || word_is(option, "--ctstate");

    if (word_is(option, "--icmp-type") || word_is(option, "--icmpv6-type")) {
        /* Only ICMP packets have a type. */
        return 1;
    }
    if ((!port_option && !state_option && !word_is(option, "-p") && !word_is(option, "--protocol"))
        || !word_values(check, word, &values, &count) || count == 0) {
        return 0;
    }
    for (size_t i = 0; i < count; i++) {
        if (port_option ? !ports_left_out(check, &values[i])
            : state_option ? !states_left_out(&values[i])
            : !WORD_IN(&values[i], protocols)) {
            return 0;
        }
    }
    return 1;
}

static const char *const commands[] = {
    "-A", "-I", "-F", "-Z", "-X", "-N", "-P",
    "--append", "--insert", "--flush", "--zero", "--delete-chain", "--new-chain", "--policy",
};
/* Options followed by one value. Every other word that starts with - is
 * refused: getopt takes abbreviations (--ju), clusters (-vj) and --opt=x. */
static const char *const value_options[] = {
    "-j", "-g", "-p", "-s", "-d", "-i", "-o", "-m", "-t",
    "--jump", "--goto", "--protocol", "--source", "--destination", "--in-interface",
    "--out-interface", "--match", "--table", "--dport", "--sport", "--dports", "--sports",
    "--destination-port", "--source-port", "--destination-ports", "--source-ports", "--state",
    "--ctstate", "--icmp-type", "--icmpv6-type", "--tcp-flags", "--limit", "--limit-burst",
    "--log-prefix", "--log-level", "--reject-with",
};

/* The words after the command: 1 plain, -1 unclassified. Sets *target. */
static int rule_words(
    struct block_check *check,
    const struct script_word *words,
    size_t count,
    const struct script_word **target,
    int *narrowed
)
{
    int inverted = 0;
    const struct script_word *values;
    size_t value_count;

    *target = NULL;
    *narrowed = 0;
    for (size_t i = 0; i < count; i++) {
        const struct script_word *word = &words[i];
        const struct script_word *value;

        if (word_is(word, "!")) {
            inverted = 1;
            continue;
        }
        if (word->text[0] != '-') {
            /* Chain names, rule numbers, policies and the second value of
             * --tcp-flags: a literal only. */
            if (!word_literal(word)) {
                return -1;
            }
            continue;
        }
        if (!WORD_IN(word, value_options) || i + 1 >= count) {
            return -1;
        }
        value = &words[++i];
        /* A $name that is empty would hand the option the next word. */
        if (!word_values(check, value, &values, &value_count) || value_count == 0) {
            return -1;
        }
        if (word_is(word, "-t") || word_is(word, "--table")) {
            if (!word_is(value, "filter")) {
                return -1;
            }
        } else if (word_is(word, "-j") || word_is(word, "--jump") || word_is(word, "-g") || word_is(word, "--goto")) {
            if (*target != NULL || value->text[0] == '$') {
                return -1;
            }
            *target = value;
        } else if (!inverted && narrows(check, word, value)) {
            *narrowed = 1;
        }
        inverted = 0;
    }
    return 1;
}

static int target_is(const struct script_word *target, const char *name)
{
    return target != NULL && word_is(target, name);
}

static int word_digits(const struct script_word *word)
{
    if (word->len == 0) {
        return 0;
    }
    for (size_t i = 0; i < word->len; i++) {
        if (word->text[i] < '0' || word->text[i] > '9') {
            return 0;
        }
    }
    return 1;
}

/* Removes the xtables lock options from a command line: -w/--wait with an
 * optional number (iptables takes the next word unless it starts with - or
 * !, and fails on one that is no number) and -W/--wait-interval with a
 * number. A word that is the value of an option or command (getopt hands
 * it over whatever it reads, "-i -w" names an interface) stays. 1 done,
 * -1 a value that is no number. */
static int drop_wait_options(struct script_word *words, size_t *count)
{
    static const char *const value_commands[] = {
        "-A", "-I", "-N", "-P", "--append", "--insert", "--new-chain", "--policy",
    };
    size_t kept = 0;

    for (size_t i = 0; i < *count; i++) {
        const struct script_word *word = &words[i];
        size_t values = word_is(word, "--tcp-flags") ? 2
            : WORD_IN(word, value_options) || WORD_IN(word, value_commands) ? 1 : 0;

        if (values > 0) {
            for (size_t v = 0; v <= values && i < *count; v++, i++) {
                words[kept++] = words[i];
            }
            i--;
            continue;
        }

        if (i > 0 && (word_is(word, "-w") || word_is(word, "--wait"))) {
            if (i + 1 < *count && words[i + 1].text[0] != '-' && words[i + 1].text[0] != '!') {
                if (!word_digits(&words[i + 1])) {
                    return -1;
                }
                i++;
            }
            continue;
        }
        if (i > 0 && (word_is(word, "-W") || word_is(word, "--wait-interval"))) {
            if (i + 1 >= *count || !word_digits(&words[i + 1])) {
                return -1;
            }
            i++;
            continue;
        }
        words[kept++] = *word;
    }
    *count = kept;
    return 1;
}

/* One line outside the block: 1 harmless, 0 stops the ports, -1
 * unclassified. The block appends (IPv4) or inserts (IPv6) its rules only
 * if `-C` finds none like them, so every INPUT rule before it counts; after
 * it only an insert lands ahead, and a flush of INPUT removes them. */
static int line_reached(struct block_check *check, struct script_word *words, size_t count)
{
    const struct script_word *command;
    const struct script_word *chain;
    const struct script_word *target;
    int narrowed;
    int result;

    if (count == 0) {
        return 1;
    }
    /* Loop syntax the shell accepts, or it stops before the block. */
    if (check->depth != 0 && check->awaits_do[check->depth - 1]) {
        if (count != 1 || !word_is(&words[0], "do")) {
            return -1;
        }
        check->awaits_do[check->depth - 1] = 0;
        return 1;
    }
    if (count == 1 && word_is(&words[0], "do")) {
        return -1;
    }
    if (count == 1 && word_is(&words[0], "done")) {
        return close_loop(check);
    }
    if (check->depth != 0) {
        check->body[check->depth - 1]++;
    }
    if ((result = open_loop(check, words, count)) != 0 || (result = assignment(check, words, count)) != 0) {
        return result;
    }
    if (count < 2 || !word_is(&words[0], check->tool) || drop_wait_options(words, &count) < 0
        || count < 2 || !WORD_IN(&words[1], commands)) {
        return -1;
    }
    command = &words[1];
    chain = count > 2 && words[2].text[0] != '-' && words[2].text[0] != '!' ? &words[2] : NULL;
    if (chain != NULL && !word_literal(chain)) {
        return -1;
    }
    if (rule_words(check, words + 2, count - 2, &target, &narrowed) < 0) {
        return -1;
    }
    if (word_is(command, "-F") || word_is(command, "--flush")) {
        return !check->after_block || (chain != NULL && !word_is(chain, "INPUT")) ? 1 : -1;
    }
    if (word_is(command, "-P") || word_is(command, "--policy")) {
        /* An INPUT policy applies after every rule; OUTPUT carries the replies. */
        return chain != NULL && word_is(chain, "OUTPUT") ? (count == 4 && word_is(&words[3], "ACCEPT") ? 1 : -1) : 1;
    }
    if (!word_is(command, "-A") && !word_is(command, "-I") && !word_is(command, "--append")
        && !word_is(command, "--insert")) {
        /* -Z, -X and -N change no rule. */
        return 1;
    }
    if (chain == NULL) {
        return -1;
    }
    if (word_is(chain, "OUTPUT")) {
        return target == NULL || target_is(target, "ACCEPT") || target_is(target, "LOG") ? 1 : -1;
    }
    /* FORWARD, or a chain of its own: a jump to it is judged where INPUT
     * or OUTPUT makes it. */
    if (!word_is(chain, "INPUT")) {
        return 1;
    }
    if (check->after_block && (word_is(command, "-A") || word_is(command, "--append"))) {
        return 1;
    }
    if (target == NULL || target_is(target, "ACCEPT") || target_is(target, "LOG") || narrowed) {
        return 1;
    }
    return target_is(target, "DROP") || target_is(target, "REJECT") ? 0 : -1;
}

static size_t line_end(const char *content, size_t len, size_t start)
{
    const char *newline = memchr(content + start, '\n', len - start);

    return newline != NULL ? (size_t)(newline - content) : len;
}

static int text_is(const char *text, size_t len, const char *literal)
{
    return len == strlen(literal) && memcmp(text, literal, len) == 0;
}

static int text_starts(const char *text, size_t len, const char *prefix)
{
    return len >= strlen(prefix) && memcmp(text, prefix, strlen(prefix)) == 0;
}

static int text_ends(const char *text, size_t len, const char *suffix)
{
    return len >= strlen(suffix) && memcmp(text + len - strlen(suffix), suffix, strlen(suffix)) == 0;
}

/* Letters, digits, blanks and - only. */
static int rule_chars(const char *text, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        char c = text[i];

        if (!name_char(c) && c != ' ' && c != '-') {
            return 0;
        }
    }
    return 1;
}

/* One line inside the block, leading blanks removed, in the sequence the
 * agent writes: comments, "if command -v TOOL ...; then", then for each
 * rule "if ! TOOL -C INPUT RULE 2>/dev/null; then", "TOOL ADD RULE" and
 * "fi", and a closing "fi". 1 in sequence, -1 not. */
static int block_line(struct block_state *state, const char *tool, const char *line, size_t len)
{
    static const char guard_end[] = " 2>/dev/null; then";
    size_t tool_len = strlen(tool);
    const char *add = strcmp(tool, "ip6tables") == 0 ? " -I INPUT 1 " : " -A INPUT ";
    size_t add_len = strlen(add);

    switch (state->stage) {
    case BLOCK_HEAD:
        if (text_starts(line, len, "# ")) {
            return 1;
        }
        if (text_starts(line, len, "if command -v ") && len == 14 + tool_len + strlen(" >/dev/null 2>&1; then")
            && memcmp(line + 14, tool, tool_len) == 0 && text_ends(line, len, " >/dev/null 2>&1; then")) {
            state->stage = BLOCK_GUARDS;
            return 1;
        }
        return -1;
    case BLOCK_GUARDS:
        if (text_is(line, len, "fi")) {
            /* An empty "then" is a syntax error. */
            state->stage = BLOCK_DONE;
            return state->guards > 0 ? 1 : -1;
        }
        if (!text_starts(line, len, "if ! ") || !text_ends(line, len, guard_end)
            || len <= 5 + tool_len + 10 + strlen(guard_end) || memcmp(line + 5, tool, tool_len) != 0
            || memcmp(line + 5 + tool_len, " -C INPUT ", 10) != 0) {
            return -1;
        }
        state->rule = line + 5 + tool_len + 10;
        state->rule_len = len - (5 + tool_len + 10) - strlen(guard_end);
        if (!rule_chars(state->rule, state->rule_len) || !text_ends(state->rule, state->rule_len, " -j ACCEPT")) {
            return -1;
        }
        state->stage = BLOCK_RULE;
        return 1;
    case BLOCK_RULE:
        /* The rule the guard looked for, and no other. */
        if (len != tool_len + add_len + state->rule_len || memcmp(line, tool, tool_len) != 0
            || memcmp(line + tool_len, add, add_len) != 0
            || memcmp(line + tool_len + add_len, state->rule, state->rule_len) != 0) {
            return -1;
        }
        state->stage = BLOCK_RULE_END;
        return 1;
    case BLOCK_RULE_END:
        if (!text_is(line, len, "fi")) {
            return -1;
        }
        state->guards++;
        state->stage = BLOCK_GUARDS;
        return 1;
    case BLOCK_DONE:
    default:
        return -1;
    }
}

int c300x_firewall_block_reached(
    const char *content,
    size_t len,
    const char *begin_marker,
    const char *end_marker,
    const char *tool,
    const unsigned *ports,
    size_t port_count,
    const char *const *rules,
    size_t rule_count
)
{
    struct block_check check;
    unsigned long found = 0;
    size_t start = 0;
    struct block_state block = {BLOCK_HEAD, NULL, 0, 0};
    int in_block = 0;
    int blocks = 0;
    int result = 1;

    if (content == NULL || memchr(content, '\0', len) != NULL || rule_count > sizeof(found) * 8) {
        return C300X_BLOCK_UNKNOWN;
    }
    memset(&check, 0, sizeof(check));
    check.tool = tool;
    check.ports = ports;
    check.port_count = port_count;
    while (start < len) {
        size_t end = line_end(content, len, start);
        const char *line = content + start;
        size_t line_len = end - start;
        struct script_word words[C300X_BLOCK_MAX_WORDS];
        size_t count = 0;
        size_t i = 0;
        int reached;

        if (text_is(line, line_len, begin_marker)) {
            /* A second block, or one opened inside a loop, is not ours. */
            if (in_block || blocks++ != 0 || check.depth != 0) {
                return -1;
            }
            in_block = 1;
        } else if (text_is(line, line_len, end_marker)) {
            if (!in_block || block.stage != BLOCK_DONE) {
                return -1;
            }
            in_block = 0;
            check.after_block = 1;
        } else if (in_block) {
            while (i < line_len && (line[i] == ' ' || line[i] == '\t')) {
                i++;
            }
            if (block_line(&block, tool, line + i, line_len - i) < 0) {
                return -1;
            }
            for (size_t r = 0; r < rule_count; r++) {
                if (text_is(line + i, line_len - i, rules[r])) {
                    found |= 1UL << r;
                }
            }
        } else if (start == 0 && line_len >= 2 && line[0] == '#' && line[1] == '!') {
            /* Another interpreter could run anything with this file. */
            while (line_len > 0 && (line[line_len - 1] == ' ' || line[line_len - 1] == '\t')) {
                line_len--;
            }
            if (!text_is(line, line_len, "#!/bin/sh") && !text_is(line, line_len, "#!/bin/bash")) {
                return -1;
            }
        } else {
            /* Only blanks and tabs split words; a \r is part of one. A word
             * that starts with # starts a comment (no quotes get here). */
            while (i < line_len) {
                while (i < line_len && (line[i] == ' ' || line[i] == '\t')) {
                    i++;
                }
                if (i == line_len || line[i] == '#') {
                    break;
                }
                if (count == C300X_BLOCK_MAX_WORDS) {
                    return -1;
                }
                words[count].text = line + i;
                while (i < line_len && line[i] != ' ' && line[i] != '\t') {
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
        }
        start = end + 1;
    }
    if (blocks != 1 || in_block || check.depth != 0) {
        return C300X_BLOCK_UNKNOWN;
    }
    if (result == 0) {
        return C300X_BLOCK_STOPPED;
    }
    /* A block written for other ports, or without the video rules. */
    return found == (rule_count == 0 ? 0UL : (~0UL >> (sizeof(found) * 8 - rule_count)))
        ? C300X_BLOCK_REACHED
        : C300X_BLOCK_INCOMPLETE;
}
