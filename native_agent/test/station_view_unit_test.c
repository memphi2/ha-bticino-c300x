/* The address a station-path view dials without a named unit, from the
 * station's own files. A unit that is not on the bus never answers. */
#include "../src/station_view_unit.h"

#include "../src/c300x_agent.h"
#include "../src/outdoor_units.h"
#include "../src/station_archive.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>

static int failures;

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
 * the station's default entrance, NULL without one in conf.xml. */
static void expect(const char *what, const char *rows, const char *p_default, const char *configured,
                   const char *dial)
{
    static struct c300x_station_archive station;
    static struct c300x_outdoor_units units;
    char archive[512], conf[512], out[24];

    memset(&units, 0, sizeof(units));
    c300x_station_archive_parse(&station, rows ? archive_of(rows, archive, sizeof(archive)) : NULL,
                                p_default ? conf_of(p_default, conf, sizeof(conf)) : NULL);
    c300x_outdoor_units_build(&units, &station, rows ? "ok" : "unreadable", configured, "20");
    c300x_station_view_pick(&units, configured, out, sizeof(out));
    if (strcmp(out, dial) != 0) {
        fprintf(stderr, "FAIL %s: dials %s, expected %s\n", what, out, dial);
        failures++;
    }
}

static void write_file(const char *path, const char *text)
{
    char temp[64];
    snprintf(temp, sizeof(temp), "%s.new", path);
    FILE *file = fopen(temp, "w");
    if (file == NULL || fputs(text, file) < 0 || fclose(file) != 0 || rename(temp, path) != 0) {
        fprintf(stderr, "FAIL: cannot write %s\n", path);
        failures++;
    }
}

static void expect_files(const char *what, const struct c300x_config *config, const char *dial)
{
    char out[24];
    c300x_station_view_unit(config, out, sizeof(out));
    if (strcmp(out, dial) != 0) {
        fprintf(stderr, "FAIL %s: dials %s, expected %s\n", what, out, dial);
        failures++;
    }
}

int main(void)
{
    /* The field case: the only outdoor unit is at 21, nothing configured. */
    expect("only unit at 21, factory default 20", "<ist where=\"1\"/>", "0", "20", "21");
    expect("only unit at 21, default 21", "<ist where=\"1\"/>", "1", "20", "21");
    expect("only unit at 21, no default in conf.xml", "<ist where=\"1\"/>", NULL, "20", "21");
    expect("only unit behind an interface", "<ist where=\"1#2\"/>", "0", "20", "21#2");
    /* A station whose unit is at 20 dials what it dialed. */
    expect("only unit at 20", "<ist where=\"0\"/>", "0", "20", "20");
    expect("unit 20#2 dials the default address", "<ist where=\"0#2\"/>", "0", "20", "20");
    expect("unit 20#2 without a default in conf.xml", "<ist where=\"0#2\"/>", NULL, "20", "20");
    expect("units 20 and 21", "<ist where=\"0\"/><ist where=\"1\"/>", "0", "20", "20");
    /* Several units: the station's default entrance when a unit is there. */
    expect("default 22 of 21, 22", "<ist where=\"1\"/><ist where=\"2\"/>", "2", "20", "22");
    expect("default 22 of 20, 22", "<ist where=\"0\"/><ist where=\"2\"/>", "2", "20", "22");
    expect("default 21#3 behind an interface", "<ist where=\"2\"/><ist where=\"1#3\"/>", "1", "20", "21");
    /* Several units and a default without a unit: the configured address
     * when a unit is there, else the archive's first. */
    expect("configured 22 of 21, 22", "<ist where=\"1\"/><ist where=\"2\"/>", "0", "22", "22");
    expect("first of 22, 21", "<ist where=\"2\"/><ist where=\"1\"/>", "0", "20", "22");
    expect("first of 21, 22 without a default", "<ist where=\"1\"/><ist where=\"2\"/>", NULL, "20", "21");
    /* Units the station cannot view are no target. */
    expect("only viewable unit", "<ist where=\"96\"/><ist where=\"3\"/>", "0", "20", "23");
    /* Without a list: as before. */
    expect("empty archive", "", "1", "20", "20");
    expect("unreadable archive", NULL, "1", "20", "20");
    expect("unreadable archive, configured 22", NULL, NULL, "22", "22");
    expect("unreadable archive, nothing configured", NULL, NULL, "", "20");

    /* The station's files, read again when they change. */
    static struct c300x_config config;
    strcpy(config.video_sip_devaddr, "20");
    strcpy(config.lock_address, "20");
    expect_files("no files", &config, "20");
    write_file(C300X_ARCHIVE_XML_PATH, "<archive><obj id=\"10050\" cid=\"10050\" dev=\"2\"><ist where=\"1\"/></obj></archive>");
    expect_files("archive appears", &config, "21");
    write_file(C300X_ARCHIVE_XML_PATH, "<archive><obj id=\"10050\" cid=\"10050\" dev=\"2\"><ist where=\"1\"/>"
               "<ist where=\"2\"/></obj></archive>");
    expect_files("second unit", &config, "21");
    char conf[512];
    write_file(C300X_CONF_XML_PATH, conf_of("2", conf, sizeof(conf)));
    expect_files("default entrance set", &config, "22");
    strcpy(config.video_sip_devaddr, "21");
    write_file(C300X_CONF_XML_PATH, conf_of("0", conf, sizeof(conf)));
    expect_files("configured among several", &config, "21");
    expect_files("no configuration", NULL, "21");
    unlink(C300X_ARCHIVE_XML_PATH);
    expect_files("archive gone", &config, "21");

    if (failures == 0) printf("ok\n");
    return failures == 0 ? 0 : 1;
}
