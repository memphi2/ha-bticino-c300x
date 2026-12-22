#include "overlay_delta.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* Changes of more lines than this cannot be kept. The trace of the line
 * comparison then stays below 8 MB. */
#define MAX_CHANGED_LINES 2000

struct edit {
    unsigned char *data;
    size_t len, cap;
    int failed;
    char step;                  /* the step not written yet, or 0 */
    size_t count;
    const unsigned char *bytes; /* of an 'I' step */
};

static void reserve(struct edit *edit, size_t more)
{
    unsigned char *grown;
    size_t cap = edit->cap ? edit->cap : 4096;

    if (edit->failed || edit->len + more <= edit->cap) {
        return;
    }
    while (cap < edit->len + more) {
        cap *= 2;
    }
    if ((grown = realloc(edit->data, cap)) == NULL) {
        edit->failed = 1;
        return;
    }
    edit->data = grown;
    edit->cap = cap;
}

static void write_step(struct edit *edit)
{
    if (edit->step == 0 || edit->count == 0) {
        edit->step = 0;
        return;
    }
    if (edit->count > UINT32_MAX) {
        edit->failed = 1;
        return;
    }
    reserve(edit, 5 + (edit->step == 'I' ? edit->count : 0));
    if (!edit->failed) {
        unsigned char *at = edit->data + edit->len;
        at[0] = (unsigned char)edit->step;
        at[1] = (unsigned char)(edit->count >> 24);
        at[2] = (unsigned char)(edit->count >> 16);
        at[3] = (unsigned char)(edit->count >> 8);
        at[4] = (unsigned char)edit->count;
        if (edit->step == 'I') {
            memcpy(at + 5, edit->bytes, edit->count);
        }
        edit->len += 5 + (edit->step == 'I' ? edit->count : 0);
    }
    edit->step = 0;
}

/* Steps of one kind in a row become one; inserted bytes must follow on. */
static void step(struct edit *edit, char kind, size_t count, const unsigned char *bytes)
{
    if (count == 0) {
        return;
    }
    if (edit->step == kind && (kind != 'I' || edit->bytes + edit->count == bytes)) {
        edit->count += count;
        return;
    }
    write_step(edit);
    edit->step = kind;
    edit->count = count;
    edit->bytes = bytes;
}

/* Only the bytes that differ are inserted: none of the original's goes in. */
static void same_length(struct edit *edit, const unsigned char *a, const unsigned char *b, size_t n)
{
    size_t kept = 0, at = 0;

    while (at < n) {
        size_t start;

        if (a[at] == b[at]) {
            at++;
            continue;
        }
        start = at;
        while (at < n && a[at] != b[at]) {
            at++;
        }
        step(edit, 'C', start - kept, NULL);
        step(edit, 'S', at - start, NULL);
        step(edit, 'I', at - start, b + start);
        kept = at;
    }
    step(edit, 'C', n - kept, NULL);
}

struct lines {
    const unsigned char *data;
    size_t *start;   /* count + 1 entries: the last is the end */
    uint32_t *hash;
    size_t count;
};

static int split(struct lines *lines, const unsigned char *data, size_t len)
{
    size_t count = 0, at, n = 0;

    for (at = 0; at < len; at++) {
        count += data[at] == '\n';
    }
    count += len > 0 && data[len - 1] != '\n';
    lines->data = data;
    lines->count = count;
    lines->start = malloc((count + 1) * sizeof(*lines->start));
    lines->hash = malloc((count + 1) * sizeof(*lines->hash));
    if (lines->start == NULL || lines->hash == NULL) {
        return 0;
    }
    lines->start[0] = 0;
    for (at = 0; at < len; at++) {
        if (data[at] == '\n' || at + 1 == len) {
            lines->start[++n] = at + 1;
        }
    }
    for (size_t i = 0; i < count; i++) {
        uint32_t h = 2166136261u;
        for (at = lines->start[i]; at < lines->start[i + 1]; at++) {
            h = (h ^ data[at]) * 16777619u;
        }
        lines->hash[i] = h;
    }
    return 1;
}

static size_t line_len(const struct lines *lines, size_t i)
{
    return lines->start[i + 1] - lines->start[i];
}

static int same_line(const struct lines *a, size_t i, const struct lines *b, size_t j)
{
    return a->hash[i] == b->hash[j] && line_len(a, i) == line_len(b, j)
        && memcmp(a->data + a->start[i], b->data + b->start[j], line_len(a, i)) == 0;
}

/* One line of the result: 'C' and 'S' name a line of the original, 'I' one
 * of the patched file. */
struct line_step {
    char kind;
    size_t line;
};

/* The furthest point of round d on diagonal k, from round d - 1 (prev): a
 * line inserted from diagonal k + 1 or one left out from k - 1, never past
 * the end of either file. 'I' or 'S', 0 when neither is possible. */
static char pick(const long *prev, long d, long k, long n, long m, long *x)
{
    long down = k + 1 <= d - 1 && prev[(k + 1 + d - 1) / 2] >= 0 ? prev[(k + 1 + d - 1) / 2] : -1;
    long right = k - 1 >= -(d - 1) && prev[(k - 1 + d - 1) / 2] >= 0 ? prev[(k - 1 + d - 1) / 2] + 1 : -1;

    if (down >= 0 && down - k > m) {
        down = -1;
    }
    if (right > n) {
        right = -1;
    }
    if (down < 0 && right < 0) {
        return 0;
    }
    *x = down >= right ? down : right;
    return down >= right ? 'I' : 'S';
}

/* The shortest line edit (Myers, "An O(ND) Difference Algorithm") between
 * lines [lo_a, lo_a + n) and [lo_b, lo_b + m); round d keeps the furthest
 * point of each of its diagonals, -1 for none. */
static int middle(struct edit *edit, const struct lines *a, const struct lines *b, size_t lo_a, long n,
    size_t lo_b, long m)
{
    long limit = n + m < MAX_CHANGED_LINES ? n + m : MAX_CHANGED_LINES, found = -1;
    long **trace = calloc((size_t)(limit + 1), sizeof(*trace));
    struct line_step *steps = NULL;
    size_t count = 0;
    int ok = 0;

    if (trace == NULL) {
        return 0;
    }
    for (long d = 0; d <= limit && found < 0; d++) {
        if ((trace[d] = malloc((size_t)(d + 1) * sizeof(**trace))) == NULL) {
            goto done;
        }
        for (long k = -d; k <= d; k += 2) {
            long x = 0, y;
            if (d > 0 && pick(trace[d - 1], d, k, n, m, &x) == 0) {
                trace[d][(k + d) / 2] = -1;
                continue;
            }
            y = x - k;
            while (x < n && y < m && same_line(a, lo_a + (size_t)x, b, lo_b + (size_t)y)) {
                x++;
                y++;
            }
            trace[d][(k + d) / 2] = x;
            if (x == n && y == m) {
                found = d;
            }
        }
    }
    if (found < 0 || (steps = malloc((size_t)(n + m + 1) * sizeof(*steps))) == NULL) {
        goto done;
    }
    for (long d = found, x = n, y = m; d >= 0; d--) {
        long k = x - y, start = 0;
        char kind = d > 0 ? pick(trace[d - 1], d, k, n, m, &start) : 'C';

        if (kind == 0) {
            goto done;
        }
        while (x > start) {
            steps[count++] = (struct line_step){'C', lo_a + (size_t)--x};
        }
        if (d == 0) {
            break;
        }
        if (kind == 'I') {
            y = x - k - 1;
            steps[count++] = (struct line_step){'I', lo_b + (size_t)y};
        } else {
            x--;
            y = x - k + 1;
            steps[count++] = (struct line_step){'S', lo_a + (size_t)x};
        }
    }
    while (count > 0) {
        const struct line_step *s = &steps[--count];
        const struct lines *of = s->kind == 'I' ? b : a;
        step(edit, s->kind, line_len(of, s->line), of->data + of->start[s->line]);
    }
    ok = 1;
done:
    for (long d = 0; d <= limit; d++) {
        free(trace[d]);
    }
    free(trace);
    free(steps);
    return ok;
}

static int by_line(struct edit *edit, const unsigned char *a_data, size_t a_len,
    const unsigned char *b_data, size_t b_len)
{
    struct lines a = {0}, b = {0};
    size_t head = 0, tail = 0;
    int ok = split(&a, a_data, a_len) && split(&b, b_data, b_len);

    while (ok && head < a.count && head < b.count && same_line(&a, head, &b, head)) {
        head++;
    }
    while (ok && tail < a.count - head && tail < b.count - head
           && same_line(&a, a.count - 1 - tail, &b, b.count - 1 - tail)) {
        tail++;
    }
    if (ok) {
        step(edit, 'C', a.start[head], NULL);
        ok = middle(edit, &a, &b, head, (long)(a.count - tail - head), head, (long)(b.count - tail - head));
        step(edit, 'C', a_len - a.start[a.count - tail], NULL);
    }
    free(a.start);
    free(a.hash);
    free(b.start);
    free(b.hash);
    return ok;
}

int c300x_overlay_delta_make(const unsigned char *original, size_t original_len,
    const unsigned char *patched, size_t patched_len, unsigned char **edit_out, size_t *edit_len)
{
    struct edit edit = {0};
    int ok;

    *edit_out = NULL;
    *edit_len = 0;
    if (original_len == patched_len) {
        same_length(&edit, original, patched, patched_len);
        ok = 1;
    } else {
        ok = by_line(&edit, original, original_len, patched, patched_len);
    }
    write_step(&edit);
    /* Checked once by building the file from it. */
    if (ok && !edit.failed) {
        unsigned char *built;
        ok = c300x_overlay_delta_apply(original, original_len, edit.data, edit.len, patched_len, &built)
            && memcmp(built, patched, patched_len) == 0;
        free(built);
    }
    if (!ok || edit.failed) {
        free(edit.data);
        return 0;
    }
    *edit_out = edit.data;
    *edit_len = edit.len;
    return 1;
}

int c300x_overlay_delta_apply(const unsigned char *original, size_t original_len,
    const unsigned char *edit, size_t edit_len, size_t patched_len, unsigned char **patched)
{
    unsigned char *out = malloc(patched_len + 1);
    size_t at = 0, from = 0, made = 0;

    *patched = NULL;
    if (out == NULL) {
        return 0;
    }
    while (at < edit_len) {
        size_t count;
        char kind;

        if (edit_len - at < 5) {
            goto broken;
        }
        kind = (char)edit[at];
        count = ((size_t)edit[at + 1] << 24) | ((size_t)edit[at + 2] << 16) | ((size_t)edit[at + 3] << 8) | edit[at + 4];
        at += 5;
        if (kind == 'C' && count <= original_len - from && count <= patched_len - made) {
            memcpy(out + made, original + from, count);
            from += count;
            made += count;
        } else if (kind == 'S' && count <= original_len - from) {
            from += count;
        } else if (kind == 'I' && count <= edit_len - at && count <= patched_len - made) {
            memcpy(out + made, edit + at, count);
            at += count;
            made += count;
        } else {
            goto broken;
        }
    }
    if (made != patched_len) {
        goto broken;
    }
    out[made] = '\0';
    *patched = out;
    return 1;
broken:
    free(out);
    return 0;
}
