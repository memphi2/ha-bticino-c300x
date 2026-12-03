/* The address a station-path view dials without a named unit: the station's
 * default unit, and another unit the station knows only after the default
 * did not answer a view request. */
#include "../src/station_view_unit.h"

#include "../src/c300x_agent.h"
#include "../src/outdoor_units.h"
#include "../src/station_archive.h"

#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define STORE "station-view-fallback"
#define KNOWN "station-view-default-known"

static int failures;

static void check(int ok, const char *what)
{
    if (!ok) {
        fprintf(stderr, "FAIL: %s\n", what);
        failures++;
    }
}

static void write_file(const char *path, const char *text)
{
    char temp[64];
    snprintf(temp, sizeof(temp), "%s.new", path);
    FILE *file = fopen(temp, "w");
    check(file != NULL && fputs(text, file) >= 0 && fclose(file) == 0 && rename(temp, path) == 0, path);
}

static const char *archive_of(const char *rows, char *out, size_t len)
{
    snprintf(out, len, "<archive><obj id=\"10050\" cid=\"10050\" dev=\"2\">%s</obj></archive>", rows);
    return out;
}

static const char *conf_of(const char *address, char *out, size_t len)
{
    snprintf(out, len, "<configuratore><setup><vdes><communication><dev>1</dev><address>1</address>"
             "<p_default><dev>2</dev><address>%s</address></p_default></communication></vdes></setup>"
             "</configuratore>", address);
    return out;
}

/* rows: the archive's units, NULL without a readable archive; p_default:
 * the station's default entrance, NULL without one in conf.xml; heard: the
 * lines of outdoor-units-seen; silent: an address that did not answer
 * besides the default. fallback "": the station knows no other unit. */
static void expect(const char *what, const char *rows, const char *p_default, const char *configured,
                   const char *heard, const char *silent, const char *standard, const char *fallback)
{
    static struct c300x_station_archive station;
    static struct c300x_outdoor_units units;
    char archive[512], conf[512], dial[24], other[24] = "", quiet[2][C300X_MEDIA_TARGET_LEN];

    memset(&units, 0, sizeof(units));
    c300x_station_archive_parse(&station, rows ? archive_of(rows, archive, sizeof(archive)) : NULL,
                                p_default ? conf_of(p_default, conf, sizeof(conf)) : NULL);
    c300x_outdoor_units_build(&units, &station, rows ? "ok" : "unreadable", configured, "20");
    if (heard) {
        write_file("heard", heard);
        c300x_outdoor_units_load_seen(&units, "heard");
    }
    c300x_station_view_standard(&units, configured, dial, sizeof(dial));
    snprintf(quiet[0], sizeof(quiet[0]), "%s", dial);
    snprintf(quiet[1], sizeof(quiet[1]), "%s", silent ? silent : "");
    /* Another unit only while nothing shows one at the default address. */
    int found = !c300x_station_view_evidence(&units, dial)
        && c300x_station_view_candidate(&units, dial, quiet, silent ? 2 : 1, other, sizeof(other));
    if (strcmp(dial, standard) != 0 || found != (fallback[0] != '\0') || strcmp(other, fallback) != 0) {
        fprintf(stderr, "FAIL %s: dials %s then %s, expected %s then %s\n", what, dial, other, standard, fallback);
        failures++;
    }
}

static void rule(void)
{
    /* The default unit, whether or not the archive lists it: the archive
     * only has the units someone added to the display. */
    expect("factory station, empty archive", "", "0", "20", NULL, NULL, "20", "");
    expect("unit at 20 only", "<ist where=\"0\"/>", "0", "20", NULL, NULL, "20", "");
    /* A listed default unit that does not answer is busy: no other unit. */
    expect("20 and 21, default 20", "<ist where=\"0\"/><ist where=\"1\"/>", "0", "20", NULL, NULL, "20", "");
    expect("20 and 21, default 21", "<ist where=\"0\"/><ist where=\"1\"/>", "1", "20", NULL, NULL, "21", "");
    expect("only 21 listed, default 20", "<ist where=\"1\"/>", "0", "20", NULL, NULL, "20", "21");
    expect("default 21, empty archive", "", "1", "20", NULL, NULL, "21", "");
    expect("default 21, only 21 listed", "<ist where=\"1\"/>", "1", "20", NULL, NULL, "21", "");
    /* Behind an apartment interface: the default address, and no other unit. */
    expect("20#2 is the default unit", "<ist where=\"0#2\"/>", "0", "20", NULL, NULL, "20", "");
    expect("21#3 beside the default", "<ist where=\"1#3\"/>", "0", "20", NULL, NULL, "20", "21#3");
    /* Without the station's files: the configured address, else 20. */
    expect("unreadable files", NULL, NULL, "20", NULL, NULL, "20", "");
    expect("unreadable files, configured 22", NULL, NULL, "22", NULL, NULL, "22", "");
    expect("unreadable files, nothing configured", NULL, NULL, "", NULL, NULL, "20", "");
    expect("no default in conf.xml", "<ist where=\"1\"/>", NULL, "20", NULL, NULL, "20", "21");
    /* Several other units: the archive's order, then the heard ones; one
     * that did not answer either is passed over. */
    expect("first of 22, 21", "<ist where=\"2\"/><ist where=\"1\"/>", "0", "20", NULL, NULL, "20", "22");
    expect("22 did not answer", "<ist where=\"2\"/><ist where=\"1\"/>", "0", "20", NULL, "22", "20", "21");
    expect("archive before heard", "<ist where=\"3\"/>", "0", "20", "21 21\n", NULL, "20", "23");
    expect("heard only", "", "0", "20", "21 21\n", NULL, "20", "21");
    expect("heard only, it did not answer", "", "0", "20", "21 21\n", "21", "20", "");
    /* The default unit got its full address from a frame of its own: it is there. */
    expect("the default was heard", "<ist where=\"1\"/>", "0", "20", "20 20#2\n", NULL, "20", "");
    expect("a unit the station cannot view", "<ist where=\"96\"/>", "0", "20", NULL, NULL, "20", "");
    unlink("heard");
    char where[C300X_UNIT_WHERE_LEN];
    check(c300x_station_view_caller("*8*9#1#4*20##", where, sizeof(where)) && !strcmp(where, "20"), "a ring of 20");
    check(c300x_station_view_caller("*8*9#1#4*20#2##", where, sizeof(where)) && !strcmp(where, "20#2"), "a ring of 20#2");
    /* The view frame and the station's own view request are no ring. */
    check(!c300x_station_view_caller("*8*1#5#4#20*11##", where, sizeof(where)), "a view frame");
    check(!c300x_station_view_caller("*8*4#111*20##", where, sizeof(where)), "a view request");
    check(!c300x_station_view_caller("*8*9#1#4*20", where, sizeof(where)), "a cut frame");
}

static void expect_dial(const char *what, const struct c300x_config *config, const char *dial, const char *fallback)
{
    char out[24], other[24];
    c300x_station_view_unit(config, out, sizeof(out));
    int found = c300x_station_view_fallback(config, other, sizeof(other));
    if (strcmp(out, dial) != 0 || found != (fallback[0] != '\0') || strcmp(other, fallback) != 0) {
        fprintf(stderr, "FAIL %s: dials %s (fallback %s), expected %s (%s)\n", what, out, other, dial, fallback);
        failures++;
    }
}

static unsigned long long stored_in(const char *path, char *text, size_t len);
static unsigned long long stored(char *text, size_t len) { return stored_in(STORE, text, len); }

static unsigned long long stored_in(const char *path, char *text, size_t len)
{
    struct stat st;
    FILE *file = fopen(path, "r");
    text[0] = '\0';
    if (file == NULL) return 0;
    if (fgets(text, (int)len, file) == NULL) text[0] = '\0';
    fclose(file);
    return stat(path, &st) == 0 ? (unsigned long long)st.st_ino : 0;
}

int main(int argc, char **argv)
{
    static struct c300x_config config;
    char none[1][C300X_MEDIA_TARGET_LEN] = {""}, quiet[2][C300X_MEDIA_TARGET_LEN], text[512], conf[512];
    const char *phase = argc > 1 ? argv[1] : "rule";

    strcpy(config.video_sip_devaddr, "20");
    strcpy(config.lock_address, "20");
    strcpy(config.config_path, "./agent.json");
    if (!strcmp(phase, "rule")) {
        rule();
    } else if (!strcmp(phase, "learn")) {
        /* The agent starts while the station boots: conf.xml is not there
         * yet, or not whole. The configured address is dialed, nothing is
         * learned and what is stored stays; each use reads again. */
        write_file(C300X_ARCHIVE_XML_PATH, "<archive><obj id=\"10050\" cid=\"10050\" dev=\"2\"><ist where=\"1\"/></obj></archive>");
        write_file(STORE, "21 22\n");
        snprintf(quiet[0], sizeof(quiet[0]), "20");
        for (int cut = 0; cut < 2; cut++) {
            expect_dial(cut ? "a cut conf.xml" : "no conf.xml", &config, "20", "");
            c300x_station_view_no_answer(&config, "20", quiet, 1);
            c300x_station_view_heard(&config, "20");
            c300x_station_view_answered("20");
            expect_dial("nothing learned before the files were read", &config, "20", "");
            check(stored(text, sizeof(text)) != 0 && !strcmp(text, "21 22\n")
                  && stored_in(KNOWN, text, sizeof(text)) == 0, "the stored state is left alone");
            write_file(C300X_CONF_XML_PATH, "<configuratore><setup><vdes><communication><dev>1</dev>");
        }
        /* conf.xml is there: read now, and from here on kept. The stored
         * fallback is for another default address: none. */
        write_file(C300X_CONF_XML_PATH, conf_of("0", conf, sizeof(conf)));
        expect_dial("the default", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "a fallback of another default address is removed");
        /* Only 21 is listed and the default 20 is dialed until it does not answer. */
        c300x_station_view_answered("21");
        c300x_station_view_heard(&config, "21");
        c300x_station_view_no_answer(&config, "22", none, 0);
        expect_dial("another unit's silence says nothing", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "nothing stored before a fallback");
        c300x_station_view_no_answer(&config, "20", quiet, 1);
        expect_dial("the default did not answer", &config, "21", "21");
        unsigned long long written = stored(text, sizeof(text));
        check(written != 0 && !strcmp(text, "20 21\n"), "the fallback is stored with its default address");
        /* Starts that work, and the default's repeated silence, write nothing. */
        for (int i = 0; i < 5; i++) {
            expect_dial("kept", &config, "21", "21");
            c300x_station_view_answered("21");
            c300x_station_view_no_answer(&config, "20", quiet, 1);
        }
        check(stored(text, sizeof(text)) == written, "no write while the fallback stays");
    } else if (!strcmp(phase, "restart")) {
        /* A new agent: the learned unit at once, without asking the default. */
        unsigned long long written = stored(text, sizeof(text));
        expect_dial("after a restart", &config, "21", "21");
        check(written != 0 && stored(text, sizeof(text)) == written, "reading the fallback writes nothing");
        /* The fallback does not answer itself: it ends; the default, which
         * did not answer either, is not left for it again. */
        snprintf(quiet[0], sizeof(quiet[0]), "20");
        snprintf(quiet[1], sizeof(quiet[1]), "21");
        c300x_station_view_no_answer(&config, "21", quiet, 2);
        expect_dial("the fallback did not answer", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "its file is removed");
        c300x_station_view_no_answer(&config, "20", quiet, 2);
        expect_dial("no other unit that answers", &config, "20", "");
        /* Later 21 answers again. */
        c300x_station_view_no_answer(&config, "20", quiet, 1);
        expect_dial("learned again", &config, "21", "21");
        check(stored(text, sizeof(text)) != 0, "stored for the next phase");
        check(stored_in(KNOWN, text, sizeof(text)) == 0, "nothing showed a unit at 20");
    } else if (!strcmp(phase, "old_file")) {
        /* A file of the format before: none, and removed. */
        check(stored(text, sizeof(text)) != 0 && !strcmp(text, "20 21 21\n"), "the old file is there");
        expect_dial("an old file", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "the old file is removed");
        snprintf(quiet[0], sizeof(quiet[0]), "20");
        c300x_station_view_no_answer(&config, "20", quiet, 1);
        expect_dial("learned again", &config, "21", "21");
    } else if (!strcmp(phase, "restart_other_default")) {
        /* The installation was changed and the agent restarted: conf.xml
         * names 22, and what stood in for 20 is not dialed. */
        check(stored(text, sizeof(text)) != 0, "a fallback was stored");
        expect_dial("another default", &config, "22", "");
        check(stored(text, sizeof(text)) == 0, "the fallback of another default address is removed");
        snprintf(quiet[0], sizeof(quiet[0]), "22");
        c300x_station_view_no_answer(&config, "22", quiet, 1);
        expect_dial("learned for 22", &config, "21", "21");
        /* The station's files are read once: rewritten while the agent
         * runs, they change nothing. */
        write_file(C300X_CONF_XML_PATH, conf_of("0", conf, sizeof(conf)));
        write_file(C300X_ARCHIVE_XML_PATH, "<archive><obj id=\"10050\" cid=\"10050\" dev=\"2\"><ist where=\"1\"/>"
                   "<ist where=\"2\"/><ist where=\"3\"/></obj></archive>");
        expect_dial("the files as read at the first use", &config, "21", "21");
        c300x_station_view_default(&config, text, sizeof(text));
        check(!strcmp(text, "22"), "the default address as read");
        /* 22 is not listed and 23 is not known, as read. */
        snprintf(quiet[1], sizeof(quiet[1]), "21");
        c300x_station_view_no_answer(&config, "21", quiet, 2);
        c300x_station_view_no_answer(&config, "22", quiet, 2);
        expect_dial("no unit that was not read", &config, "22", "");
        c300x_station_view_no_answer(&config, "22", quiet, 1);
        unlink(C300X_CONF_XML_PATH);
        unlink(C300X_ARCHIVE_XML_PATH);
        expect_dial("kept without the files", &config, "21", "21");
        check(stored(text, sizeof(text)) != 0 && !strcmp(text, "22 21\n"), "stored for 22");
        expect_dial("no configuration", NULL, "21", "21");
    } else if (!strcmp(phase, "rang") || !strcmp(phase, "viewed")) {
        /* Only 21 is listed, 20 is the default and 21 stands in for it. Then
         * 20 rings, or a view of it starts: it is there. The fallback ends,
         * and its silence later means busy. */
        snprintf(quiet[0], sizeof(quiet[0]), "20");
        c300x_station_view_no_answer(&config, "20", quiet, 1);
        expect_dial("the fallback", &config, "21", "21");
        c300x_station_view_heard(&config, "22");
        expect_dial("another unit rang", &config, "21", "21");
        if (!strcmp(phase, "rang")) c300x_station_view_heard(&config, "20#2");
        else c300x_station_view_answered("20");
        expect_dial("the default unit is there", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "the fallback's file is removed");
        unsigned long long written = stored_in(KNOWN, text, sizeof(text));
        check(written != 0 && !strcmp(text, "20\n"), "the default unit is stored as known");
        for (int i = 0; i < 3; i++) {
            c300x_station_view_no_answer(&config, "20", quiet, 1);
            expect_dial("busy, not missing", &config, "20", "");
            c300x_station_view_heard(&config, "20");
            c300x_station_view_answered("20");
        }
        check(stored_in(KNOWN, text, sizeof(text)) == written && stored(text, sizeof(text)) == 0,
              "known is written once");
    } else if (!strcmp(phase, "known_restart")) {
        /* A new agent still knows it, also with a fallback file from before. */
        snprintf(quiet[0], sizeof(quiet[0]), "20");
        expect_dial("after a restart", &config, "20", "");
        check(stored(text, sizeof(text)) == 0, "a fallback beside a known default unit is removed");
        c300x_station_view_no_answer(&config, "20", quiet, 1);
        expect_dial("busy after a restart", &config, "20", "");
    } else {
        check(0, "unknown phase");
    }
    if (failures == 0) printf("ok\n");
    return failures == 0 ? 0 : 1;
}
