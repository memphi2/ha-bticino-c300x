#include "mic_capture_device.h"

#include <dirent.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* A capture or setting back of an agent that was killed or restarted, found
 * by its name and its state directory. A capture would hold the sound device
 * and the microphone path; a setting back would act behind the new agent's back. */
static int leftover(int pid, const char *directory)
{
    /* Only the main loop comes here; the scripts are longer than a stack buffer should be. */
    static char args[8192];
    char path[64], line[128];
    const char *word[5] = {NULL};
    size_t len, at = 0;
    int uid = -1, words = 0;
    FILE *in;

    snprintf(path, sizeof(path), "/proc/%d/status", pid);
    if ((in = fopen(path, "r")) == NULL) {
        return 0;
    }
    while (fgets(line, sizeof(line), in) != NULL && sscanf(line, "Uid: %d", &uid) != 1) {
    }
    fclose(in);
    snprintf(path, sizeof(path), "/proc/%d/cmdline", pid);
    if (uid != (int)getuid() || (in = fopen(path, "r")) == NULL) {
        return 0;
    }
    len = fread(args, 1, sizeof(args) - 1, in);
    fclose(in);
    args[len] = '\0';
    for (; words < 5 && at < len; at += strlen(args + at) + 1) {
        word[words++] = args + at;
    }
    return words == 5 && strcmp(word[0], "/bin/sh") == 0 && strcmp(word[1], "-c") == 0
        && strcmp(word[4], directory) == 0
        && (strcmp(word[3], C300X_MIC_CAPTURE_NAME) == 0 || strcmp(word[3], C300X_MIC_RESTORE_NAME) == 0);
}

int c300x_mic_capture_end_leftover(void)
{
    DIR *proc = opendir("/proc");
    struct dirent *entry;
    int found = 0;

    while (proc != NULL && (entry = readdir(proc)) != NULL) {
        pid_t pid = (pid_t)atoi(entry->d_name);
        if (pid > 1 && pid != getpid() && getpgid(pid) == pid
            && leftover((int)pid, c300x_mic_capture_state_dir())) {
            found = kill(-pid, SIGKILL) == 0 || found;
        }
    }
    if (proc != NULL) {
        closedir(proc);
    }
    return found;
}
