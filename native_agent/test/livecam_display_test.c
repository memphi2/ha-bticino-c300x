/* Drives the live camera's player and display plane without the agent:
 * livecam_display_test CASE. Paths and stand-ins come from the environment. */
#include "../src/livecam_plane.h"
#include "../src/livecam_player.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>

static unsigned char unit[200 * 1024];

static void feed(struct c300x_livecam_player *player, int type, size_t len)
{
    memset(unit, 0x40 + type, len);
    unit[0] = (unsigned char)(0x60 | type);
    c300x_livecam_player_unit(player, unit, len);
}

static void wait_ms(struct c300x_livecam_player *player, struct c300x_livecam_plane *plane, int ms)
{
    for (; ms > 0; ms -= 10) {
        if (player != NULL) c300x_livecam_player_tick(player);
        if (plane != NULL) c300x_livecam_plane_tick(plane);
        usleep(10000);
    }
}

static void report(const struct c300x_livecam_player *player)
{
    printf("running=%d key_frames=%u dropped=%lu resync=%d\n", c300x_livecam_player_running(player),
        player->key_frames, player->dropped, player->resync);
}

int main(int argc, char **argv)
{
    struct c300x_livecam_player player;
    struct c300x_livecam_plane plane;
    const char *test = argc == 2 ? argv[1] : "";

    c300x_livecam_player_init(&player);
    c300x_livecam_plane_init(&plane);
    if (strcmp(test, "play") == 0 || strcmp(test, "player-left") == 0) {
        int first = c300x_livecam_player_start(&player);
        printf("start=%d again=%d\n", first, c300x_livecam_player_start(&player));
        feed(&player, 7, 12);
        feed(&player, 8, 4);
        feed(&player, 1, 40);  /* before the first key frame: left out */
        feed(&player, 5, 3000);
        feed(&player, 1, 40);
        wait_ms(&player, NULL, 300);
        report(&player);
        if (strcmp(test, "player-left") == 0) {
            fflush(stdout);
            _exit(0);
        }
        c300x_livecam_player_stop(&player);
        report(&player);
    } else if (strcmp(test, "stall") == 0) {
        printf("start=%d\n", c300x_livecam_player_start(&player));
        for (int i = 0; i < 12; i++) {
            feed(&player, 5, sizeof(unit));
        }
        report(&player);
        feed(&player, 1, 40);   /* fits, but builds on a key frame that was left out */
        feed(&player, 8, 4);
        report(&player);
        wait_ms(&player, NULL, 300);
        c300x_livecam_player_stop(&player);
    } else if (strcmp(test, "exit") == 0) {
        printf("start=%d\n", c300x_livecam_player_start(&player));
        wait_ms(&player, NULL, 500);
        report(&player);
        c300x_livecam_player_stop(&player);
    } else if (strcmp(test, "plane") == 0) {
        c300x_livecam_plane_recover();
        printf("available=%d unarmed_hide=%d\n", c300x_livecam_plane_available(), c300x_livecam_plane_hide(&plane));
        int first = c300x_livecam_plane_arm(&plane);
        int again = c300x_livecam_plane_arm(&plane);
        printf("arm=%d again=%d armed=%d\n", first, again, c300x_livecam_plane_armed(&plane));
        wait_ms(NULL, &plane, 200);
        int hide = c300x_livecam_plane_hide(&plane);
        printf("hide=%d hidden=%d marker=%d\n", hide, plane.hidden,
            access(getenv("C300X_LIVECAM_HIDDEN_FILE"), F_OK) == 0);
        printf("seen=%d busy=%d\n", c300x_livecam_video_seen(), c300x_livecam_video_busy());
        c300x_livecam_video_blank();
        printf("seen=%d\n", c300x_livecam_video_seen());
        c300x_livecam_plane_show(&plane);
        printf("hidden=%d marker=%d armed=%d\n", plane.hidden, access(getenv("C300X_LIVECAM_HIDDEN_FILE"), F_OK) == 0,
            c300x_livecam_plane_armed(&plane));
        c300x_livecam_plane_disarm(&plane);
        wait_ms(NULL, &plane, 300);
        printf("armed=%d\n", c300x_livecam_plane_armed(&plane));
    } else if (strcmp(test, "plane-left") == 0) {
        printf("arm=%d\n", c300x_livecam_plane_arm(&plane));
        wait_ms(NULL, &plane, 200);
        printf("hide=%d\n", c300x_livecam_plane_hide(&plane));
        fflush(stdout);
        _exit(0);
    } else if (strcmp(test, "recover") == 0) {
        c300x_livecam_plane_recover();
        printf("marker=%d\n", access(getenv("C300X_LIVECAM_HIDDEN_FILE"), F_OK) == 0);
    } else {
        return 2;
    }
    return 0;
}
