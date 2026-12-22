/* Keep the monitor's palette without decoding another full-screen image. */
struct panel_theme {
    const char *name;
    int canvas, surface, accent, bar, selected;
};

static const struct panel_theme themes[] = {
    {"",         0x0e1219, 0x1c232e, 0x86dbfa, 0x141922, 0x203645},
    {"home",     0x15162b, 0x302737, 0xffb492, 0x201e32, 0x563444},
    {"infinite", 0x1b1712, 0x30291f, 0xffd692, 0x231e17, 0x51402a},
    {"iron",     0x141517, 0x292b2e, 0xe1e6eb, 0x1f2022, 0x42464a},
    {"maze",     0x200f16, 0x391b23, 0xffac98, 0x2a131c, 0x632735},
    {"rain",     0x0b1c25, 0x173440, 0xafe8e7, 0x102730, 0x25505c},
    {"security", 0x11142e, 0x232859, 0x9fe0ff, 0x191f44, 0x3c4284},
    {"wave",     0x030d25, 0x09234b, 0x89cbff, 0x06183b, 0x103e75},
};
static const struct panel_theme *palette = themes;

static void select_theme(const char *name)
{
    palette = themes;
    for (size_t i = 1; name && i < sizeof(themes)/sizeof(themes[0]); ++i)
        if (!strcmp(name, themes[i].name)) {
            palette = &themes[i];
            break;
        }
}
