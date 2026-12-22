#ifndef C300X_COMMAND_JOB_H
#define C300X_COMMAND_JOB_H

#include <poll.h>
#include <stddef.h>
#include <sys/types.h>

#define C300X_COMMAND_OUTPUT_SIZE 4096

struct c300x_command_job {
    pid_t pid;
    int output_fd;
    int failed;
    int exit_status; /* -1 unless the command exited by itself */
    int exit_signal; /* the signal that ended it, else 0 */
    int complete;
    int timed_out; /* the deadline passed, not an output overflow */
    /* Set after the start: 0 kills the process group at once at the deadline
     * or close; otherwise SIGTERM first and SIGKILL this much later. */
    int term_grace_ms;
    long long kill_ms; /* 0: no SIGTERM sent yet; -1: SIGKILL sent */
    long long deadline_ms;
    size_t used;
    char output[C300X_COMMAND_OUTPUT_SIZE];
    char *capture_output;
    size_t capture_size;
};

void c300x_command_job_init(struct c300x_command_job *job);
struct c300x_qml_options {
    int dynamic_homepage; /* -1 inherits the layout environment */
    char display_mode[sizeof("renderer")]; /* empty preserves the installed mode */
};

int c300x_command_job_start(struct c300x_command_job *job, const char *program,
    const char *argument, const struct c300x_qml_options *options, int timeout_ms);
/* Legacy capture semantics: retain a bounded prefix and discard excess output.
 * The caller owns the buffer until completion/close; ordinary jobs still fail
 * on overflow of their unchanged 4096-byte buffer. */
int c300x_command_job_start_capture(struct c300x_command_job *job, const char *program,
    const char *argument, char *out, size_t out_len, int timeout_ms);
/* Exit-status-only commands that ignore output. timeout_ms 0 waits as long
 * as the command runs; otherwise the job fails and is killed at the deadline. */
int c300x_command_job_start_wait(struct c300x_command_job *job, const char *program,
    char *const argv[], int timeout_ms);
/* Like start_wait with a deadline, and the command writes its output to
 * stdout_fd (a descriptor above stderr, a client's socket). The caller still
 * owns its own copy of the descriptor and closes it. */
int c300x_command_job_start_stdout(struct c300x_command_job *job, const char *program,
    char *const argv[], int stdout_fd, int timeout_ms);
/* Like start_wait without a deadline, and socket_fd (above stderr) is the
 * command's stdin and stdout. The caller keeps its own copy. */
int c300x_command_job_start_socket(struct c300x_command_job *job, const char *program,
    char *const argv[], int socket_fd);
/* Like start_socket, and the command gets exactly env (NULL-terminated), not
 * the agent's environment. control_fd becomes descriptor 3. */
int c300x_command_job_start_socket_env(struct c300x_command_job *job, const char *program,
    char *const argv[], int socket_fd, int control_fd, char *const env[]);
/* Like start_wait, with the (short) output kept in job->output. */
int c300x_command_job_start_output(struct c300x_command_job *job, const char *program,
    char *const argv[], int timeout_ms);
int c300x_command_job_prepare(const struct c300x_command_job *job, struct pollfd *fd);
void c300x_command_job_tick(struct c300x_command_job *job);
/* A job with a grace period gets its one SIGTERM now; the deadline or close
 * sends SIGKILL once the grace period has passed. */
void c300x_command_job_terminate(struct c300x_command_job *job);
void c300x_command_job_close(struct c300x_command_job *job);

#endif
