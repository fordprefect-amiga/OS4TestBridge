#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define OS4TB_INCOMING_DIR "SAMDROP:incoming"
#define OS4TB_PROCESSED_DIR "SAMDROP:processed"
#define OS4TB_RUNNER_PATH "SAMDROP:incoming/os4tb_guest_runner"
#define OS4TB_MAINTENANCE_DIR "SAMDROP:incoming/.os4tb_maintenance"
#define OS4TB_POLL_INTERVAL_SECONDS 1U
#define OS4TB_PROTOCOL_VERSION "1"
#define OS4TB_MAX_FIELD 192
#define OS4TB_MAX_PATH 512

static volatile sig_atomic_t g_stop = 0;
static bool g_workbench_mode = false;
static bool g_runner_active = false;
#ifdef OS4TB_TEST_FAULTS
static unsigned int g_test_rename_calls = 0U;
#endif

typedef enum MaintenanceState {
    MAINT_RUNNING = 0,
    MAINT_PAUSE_REQUESTED,
    MAINT_PAUSED,
    MAINT_RECOVERING
} MaintenanceState;

typedef struct MaintenanceRequest {
    char protocol_version[16];
    char op[16];
    char request_id[80];
    char nonce[80];
    char guest_instance_id[80];
} MaintenanceRequest;

typedef struct MaintenanceAck {
    char protocol_version[16];
    char request_id[80];
    char nonce[80];
    char guest_instance_id[80];
    char guest_state[32];
    char ack_epoch[32];
    char ack_sequence[32];
} MaintenanceAck;

typedef struct AgentConfig {
    char incoming[OS4TB_MAX_PATH];
    char processed[OS4TB_MAX_PATH];
    char runner[OS4TB_MAX_PATH];
    char maintenance_dir[OS4TB_MAX_PATH];
    unsigned int poll_interval;
} AgentConfig;

typedef struct MaintenanceContext {
    MaintenanceState state;
    bool ack_written;
    unsigned long ack_sequence;
    char active_request_id[80];
    char active_nonce[80];
    char guest_instance_id[80];
} MaintenanceContext;

static void on_signal(int signo) {
    (void)signo;
    g_stop = 1;
}

static bool is_workbench_launch(int argc) {
    return argc == 0;
}

static void agent_info(const char *message) {
    if (!g_workbench_mode) {
        (void)printf("%s\n", message);
    }
}

static void agent_errorf(const char *prefix, const char *value) {
    if (!g_workbench_mode) {
        (void)fprintf(stderr, "%s: %s\n", prefix, value);
    }
}

#ifdef OS4TB_TEST_FAULTS
static unsigned int g_test_fclose_calls = 0U;

static const char *test_fault_name(void) {
    return getenv("OS4TB_TEST_FAULT");
}

static const char *test_events_path(void) {
    return getenv("OS4TB_TEST_EVENTS_FILE");
}

static void test_event(const char *name) {
    const char *path = test_events_path();
    FILE *fp = NULL;
    if (path == NULL || *path == '\0') {
        return;
    }
    fp = fopen(path, "ab");
    if (fp == NULL) {
        return;
    }
    (void)fprintf(fp, "%s\n", name);
    (void)fclose(fp);
}

static bool fault_is(const char *name) {
    const char *v = test_fault_name();
    return v != NULL && strcmp(v, name) == 0;
}

static FILE *test_fopen(const char *path, const char *mode) {
    if (fault_is("open_fail")) {
        errno = EACCES;
        test_event("open_fail");
        return NULL;
    }
    return fopen(path, mode);
}

static int test_fclose(FILE *fp) {
    g_test_fclose_calls++;
    test_event("fclose_called");
    return fclose(fp);
}

static int test_rename(const char *src, const char *dst) {
    if (fault_is("rename_eio") || fault_is("rename_eio_tmp_unlink_fail")) {
        errno = EIO;
        test_event("rename_non_eexist_fail");
        return -1;
    }
    if (fault_is("rename_eexist_once")) {
        g_test_rename_calls++;
        if (g_test_rename_calls == 1U) {
            errno = EEXIST;
            test_event("rename_eexist");
            return -1;
        }
    }
    if (fault_is("rename_eexist_unlink_fail")) {
        g_test_rename_calls++;
        if (g_test_rename_calls == 1U) {
            errno = EEXIST;
            test_event("rename_eexist");
            return -1;
        }
    }
    if (fault_is("rename_eexist_second_rename_fail")) {
        g_test_rename_calls++;
        if (g_test_rename_calls == 1U) {
            errno = EEXIST;
            test_event("rename_eexist");
            return -1;
        }
        errno = EIO;
        test_event("rename_second_fail");
        return -1;
    }
    return rename(src, dst);
}

static int test_unlink(const char *path) {
    if ((fault_is("tmp_unlink_fail") || fault_is("rename_eio_tmp_unlink_fail")) &&
        strstr(path, ".tmp.") != NULL) {
        errno = EIO;
        test_event("tmp_unlink_fail");
        return -1;
    }
    if (fault_is("rename_eexist_unlink_fail") && strstr(path, "pause.ack") != NULL &&
        strstr(path, ".tmp.") == NULL) {
        errno = EACCES;
        test_event("ack_unlink_fail");
        return -1;
    }
    if (fault_is("unlink_pause_ack_fail") && strstr(path, "pause.ack") != NULL &&
        strstr(path, ".tmp.") == NULL) {
        errno = EACCES;
        test_event("cleanup_unlink_ack_fail");
        return -1;
    }
    if (fault_is("unlink_pause_request_fail") && strstr(path, "pause.request") != NULL) {
        errno = EACCES;
        test_event("cleanup_unlink_pause_fail");
        return -1;
    }
    if (fault_is("unlink_resume_request_fail") && strstr(path, "resume.request") != NULL) {
        errno = EACCES;
        test_event("cleanup_unlink_resume_fail");
        return -1;
    }
    return unlink(path);
}
#else
static void test_event(const char *name) {
    (void)name;
}

static FILE *test_fopen(const char *path, const char *mode) {
    return fopen(path, mode);
}

static int test_fclose(FILE *fp) {
    return fclose(fp);
}

static int test_rename(const char *src, const char *dst) {
    return rename(src, dst);
}

static int test_unlink(const char *path) {
    return unlink(path);
}
#endif

static const char *env_or_default(const char *name, const char *fallback) {
    const char *v = getenv(name);
    if (v == NULL || *v == '\0') {
        return fallback;
    }
    return v;
}

static bool copy_str(char *dst, size_t cap, const char *src) {
    size_t len = strlen(src);
    if (len == 0U || len + 1U > cap) {
        return false;
    }
    memcpy(dst, src, len + 1U);
    return true;
}

static bool is_safe_field(const char *s) {
    size_t i = 0U;
    size_t len = strlen(s);
    if (len == 0U || len > 72U) {
        return false;
    }
    for (i = 0U; i < len; ++i) {
        unsigned char c = (unsigned char)s[i];
        if (!(isalnum(c) || c == '_' || c == '-' || c == '.')) {
            return false;
        }
    }
    return true;
}

static bool is_safe_request_id(const char *s) {
    size_t i = 0U;
    size_t len = strlen(s);
    if (len == 0U || len > 64U) {
        return false;
    }
    for (i = 0U; i < len; ++i) {
        unsigned char c = (unsigned char)s[i];
        if (!(isalnum(c) || c == '_' || c == '-')) {
            return false;
        }
    }
    return true;
}

static int join_path(char *out, size_t out_cap, const char *a, const char *b) {
    if (snprintf(out, out_cap, "%s/%s", a, b) <= 0) {
        return -1;
    }
    return 0;
}

static bool contains_control_chars(const char *s) {
    size_t i = 0U;
    for (i = 0U; s[i] != '\0'; ++i) {
        unsigned char c = (unsigned char)s[i];
        if (c < 0x20U || c == 0x7fU) {
            return true;
        }
    }
    return false;
}

static bool read_kv_file(const char *path, char fields[][2][OS4TB_MAX_FIELD], size_t *field_count) {
    FILE *fp = fopen(path, "rb");
    char line[256];
    size_t count = 0U;
    if (fp == NULL) {
        return false;
    }
    while (fgets(line, (int)sizeof(line), fp) != NULL) {
        char *eq = NULL;
        size_t len = strlen(line);
        if (len == sizeof(line) - 1U && line[len - 1U] != '\n') {
            fclose(fp);
            return false;
        }
        if (len > 0U && line[len - 1U] == '\n') {
            line[--len] = '\0';
        }
        if (len > 0U && line[len - 1U] == '\r') {
            line[--len] = '\0';
        }
        if (len == 0U) {
            fclose(fp);
            return false;
        }
        eq = strchr(line, '=');
        if (eq == NULL || eq == line) {
            fclose(fp);
            return false;
        }
        *eq = '\0';
        if (contains_control_chars(line) || contains_control_chars(eq + 1)) {
            fclose(fp);
            return false;
        }
        if (count >= 16U) {
            fclose(fp);
            return false;
        }
        {
            size_t i = 0U;
            for (i = 0U; i < count; ++i) {
                if (strcmp(fields[i][0], line) == 0) {
                    fclose(fp);
                    return false;
                }
            }
        }
        if (!copy_str(fields[count][0], OS4TB_MAX_FIELD, line) ||
            !copy_str(fields[count][1], OS4TB_MAX_FIELD, eq + 1)) {
            fclose(fp);
            return false;
        }
        count++;
    }
    fclose(fp);
    *field_count = count;
    return true;
}

static const char *lookup_kv(char fields[][2][OS4TB_MAX_FIELD], size_t field_count, const char *key) {
    size_t i = 0U;
    for (i = 0U; i < field_count; ++i) {
        if (strcmp(fields[i][0], key) == 0) {
            return fields[i][1];
        }
    }
    return NULL;
}

static bool is_allowed_pause_key(const char *key) {
    return strcmp(key, "protocol_version") == 0 ||
           strcmp(key, "op") == 0 ||
           strcmp(key, "maintenance_request_id") == 0 ||
           strcmp(key, "maintenance_nonce") == 0 ||
           strcmp(key, "requested_epoch") == 0;
}

static bool is_allowed_resume_key(const char *key) {
    return strcmp(key, "protocol_version") == 0 ||
           strcmp(key, "op") == 0 ||
           strcmp(key, "maintenance_request_id") == 0 ||
           strcmp(key, "maintenance_nonce") == 0 ||
           strcmp(key, "guest_instance_id") == 0 ||
           strcmp(key, "requested_epoch") == 0;
}

static bool tmp_unlink_strict(const char *tmp_path) {
    if (test_unlink(tmp_path) == 0) {
        return true;
    }
    return errno == ENOENT;
}

static bool remove_if_present(const char *path) {
    if (test_unlink(path) == 0) {
        return true;
    }
    return errno == ENOENT;
}

static bool write_pause_ack_atomically(const char *path, const char *content) {
    char tmp[OS4TB_MAX_PATH];
    FILE *fp = NULL;
    size_t content_len = strlen(content);
    int n = snprintf(tmp, sizeof(tmp), "%s.tmp.%ld", path, (long)getpid());
    if (n <= 0 || (size_t)n >= sizeof(tmp)) {
        return false;
    }
    fp = test_fopen(tmp, "wb");
    if (fp == NULL) {
        return false;
    }
    {
        size_t requested_len = content_len;
#ifdef OS4TB_TEST_FAULTS
        if (fault_is("short_write") && content_len > 0U) {
            requested_len = content_len - 1U;
            test_event("short_write_fault");
        }
#endif
        if (fwrite(content, 1, requested_len, fp) != content_len) {
            int saved_errno = errno;
            if (test_fclose(fp) != 0 && saved_errno == 0) {
                saved_errno = errno;
            }
            errno = saved_errno;
            if (!tmp_unlink_strict(tmp)) {
                return false;
            }
            return false;
        }
    }
#ifdef OS4TB_TEST_FAULTS
    if (fault_is("fflush_fail")) {
        errno = EIO;
        test_event("fflush_fail_fault");
        if (test_fclose(fp) != 0) {
            errno = EIO;
        }
        if (!tmp_unlink_strict(tmp)) {
            return false;
        }
        return false;
    }
    if (fault_is("close_fail")) {
        test_event("close_fail_fault");
        (void)test_fclose(fp);
        errno = EIO;
        if (!tmp_unlink_strict(tmp)) {
            return false;
        }
        return false;
    }
#endif
    if (fflush(fp) != 0) {
        int saved_errno = errno;
        if (test_fclose(fp) != 0 && saved_errno == 0) {
            saved_errno = errno;
        }
        errno = saved_errno;
        if (!tmp_unlink_strict(tmp)) {
            return false;
        }
        return false;
    }
    if (test_fclose(fp) != 0) {
        int saved_errno = errno;
        errno = saved_errno;
        if (!tmp_unlink_strict(tmp)) {
            return false;
        }
        return false;
    }

    if (test_rename(tmp, path) == 0) {
        return true;
    }

    if (errno == EEXIST) {
        test_event("rename_eexist_seen");
        if (!remove_if_present(path)) {
            if (!tmp_unlink_strict(tmp)) {
                return false;
            }
            return false;
        }
        if (test_rename(tmp, path) == 0) {
            return true;
        }
    }

    if (!tmp_unlink_strict(tmp)) {
        return false;
    }
    return false;
}

static bool load_pause_request(const AgentConfig *cfg, MaintenanceRequest *req, bool *exists) {
    char path[OS4TB_MAX_PATH];
    char kv[16][2][OS4TB_MAX_FIELD];
    size_t n = 0U;
    const char *pv;
    const char *op;
    const char *rid;
    const char *nonce;
    struct stat st;
    *exists = false;
    if (join_path(path, sizeof(path), cfg->maintenance_dir, "pause.request") != 0) {
        return false;
    }
    if (stat(path, &st) != 0) {
        if (errno == ENOENT) {
            return true;
        }
        return false;
    }
    if (!S_ISREG(st.st_mode)) {
        return false;
    }
    if (access(path, R_OK) != 0) {
        return false;
    }
    *exists = true;
    if (!read_kv_file(path, kv, &n)) {
        return false;
    }
    {
        size_t i = 0U;
        for (i = 0U; i < n; ++i) {
            if (!is_allowed_pause_key(kv[i][0])) {
                return false;
            }
        }
    }
    pv = lookup_kv(kv, n, "protocol_version");
    op = lookup_kv(kv, n, "op");
    rid = lookup_kv(kv, n, "maintenance_request_id");
    nonce = lookup_kv(kv, n, "maintenance_nonce");
    if (pv == NULL || op == NULL || rid == NULL || nonce == NULL) {
        return false;
    }
    if (strcmp(pv, OS4TB_PROTOCOL_VERSION) != 0 || strcmp(op, "PAUSE") != 0 ||
        !is_safe_field(rid) || !is_safe_field(nonce)) {
        return false;
    }
    memset(req, 0, sizeof(*req));
    (void)copy_str(req->protocol_version, sizeof(req->protocol_version), pv);
    (void)copy_str(req->op, sizeof(req->op), op);
    (void)copy_str(req->request_id, sizeof(req->request_id), rid);
    (void)copy_str(req->nonce, sizeof(req->nonce), nonce);
    req->guest_instance_id[0] = '\0';
    return true;
}

static bool load_resume_request(const AgentConfig *cfg, MaintenanceRequest *req, bool *exists) {
    char path[OS4TB_MAX_PATH];
    char kv[16][2][OS4TB_MAX_FIELD];
    size_t n = 0U;
    const char *pv;
    const char *op;
    const char *rid;
    const char *nonce;
    const char *gid;
    struct stat st;
    *exists = false;
    if (join_path(path, sizeof(path), cfg->maintenance_dir, "resume.request") != 0) {
        return false;
    }
    if (stat(path, &st) != 0) {
        if (errno == ENOENT) {
            return true;
        }
        return false;
    }
    if (!S_ISREG(st.st_mode)) {
        return false;
    }
    if (access(path, R_OK) != 0) {
        return false;
    }
    *exists = true;
    if (!read_kv_file(path, kv, &n)) {
        return false;
    }
    {
        size_t i = 0U;
        for (i = 0U; i < n; ++i) {
            if (!is_allowed_resume_key(kv[i][0])) {
                return false;
            }
        }
    }
    pv = lookup_kv(kv, n, "protocol_version");
    op = lookup_kv(kv, n, "op");
    rid = lookup_kv(kv, n, "maintenance_request_id");
    nonce = lookup_kv(kv, n, "maintenance_nonce");
    gid = lookup_kv(kv, n, "guest_instance_id");
    if (pv == NULL || op == NULL || rid == NULL || nonce == NULL || gid == NULL) {
        return false;
    }
    if (strcmp(pv, OS4TB_PROTOCOL_VERSION) != 0 || strcmp(op, "RESUME") != 0 ||
        !is_safe_field(rid) || !is_safe_field(nonce) || !is_safe_field(gid)) {
        return false;
    }
    memset(req, 0, sizeof(*req));
    (void)copy_str(req->protocol_version, sizeof(req->protocol_version), pv);
    (void)copy_str(req->op, sizeof(req->op), op);
    (void)copy_str(req->request_id, sizeof(req->request_id), rid);
    (void)copy_str(req->nonce, sizeof(req->nonce), nonce);
    (void)copy_str(req->guest_instance_id, sizeof(req->guest_instance_id), gid);
    return true;
}

static bool write_pause_ack(const AgentConfig *cfg, const MaintenanceContext *ctx) {
    char ack_path[OS4TB_MAX_PATH];
    char body[512];
    time_t now = time(NULL);
    if (join_path(ack_path, sizeof(ack_path), cfg->maintenance_dir, "pause.ack") != 0) {
        return false;
    }
    if (snprintf(body, sizeof(body),
                 "protocol_version=%s\nmaintenance_request_id=%s\nmaintenance_nonce=%s\n"
                 "guest_instance_id=%s\nguest_state=PAUSED\nack_epoch=%ld\nack_sequence=%lu\n",
                 OS4TB_PROTOCOL_VERSION, ctx->active_request_id, ctx->active_nonce,
                 ctx->guest_instance_id, (long)now, ctx->ack_sequence) <= 0) {
        return false;
    }
    return write_pause_ack_atomically(ack_path, body);
}

static bool clear_maintenance_controls(const AgentConfig *cfg) {
    char ack_path[OS4TB_MAX_PATH];
    char pause_path[OS4TB_MAX_PATH];
    char resume_path[OS4TB_MAX_PATH];
    if (join_path(ack_path, sizeof(ack_path), cfg->maintenance_dir, "pause.ack") != 0) {
        return false;
    }
    if (join_path(pause_path, sizeof(pause_path), cfg->maintenance_dir, "pause.request") != 0) {
        return false;
    }
    if (join_path(resume_path, sizeof(resume_path), cfg->maintenance_dir, "resume.request") != 0) {
        return false;
    }

    if (!remove_if_present(ack_path)) {
        return false;
    }
#ifdef OS4TB_TEST_FAULTS
    if (fault_is("interrupt_after_ack_remove")) {
        test_event("interrupt_after_ack_remove");
        _exit(88);
    }
#endif
    if (!remove_if_present(pause_path)) {
        return false;
    }
#ifdef OS4TB_TEST_FAULTS
    if (fault_is("interrupt_after_pause_remove")) {
        test_event("interrupt_after_pause_remove");
        _exit(89);
    }
#endif
    if (!remove_if_present(resume_path)) {
        return false;
    }
    return true;
}

static bool control_entry_exists_strict(const char *path, bool *exists) {
    struct stat st;
    if (stat(path, &st) == 0) {
        *exists = true;
        return true;
    }
    if (errno == ENOENT) {
        *exists = false;
        return true;
    }
    *exists = true;
    return false;
}

static bool maintenance_obligation_established(const MaintenanceContext *ctx) {
    if (ctx->ack_written) {
        return true;
    }
    if (ctx->active_request_id[0] != '\0' || ctx->active_nonce[0] != '\0') {
        return true;
    }
    return ctx->state == MAINT_PAUSE_REQUESTED || ctx->state == MAINT_PAUSED;
}

static bool maintenance_should_block_claims(const AgentConfig *cfg, MaintenanceContext *ctx) {
    MaintenanceRequest pause_req;
    MaintenanceRequest resume_req;
    bool pause_exists = false;
    bool resume_exists = false;
    bool ack_file_exists = false;
    struct stat maint_st;
    char ack_path[OS4TB_MAX_PATH];
    char resume_path[OS4TB_MAX_PATH];

    if (stat(cfg->maintenance_dir, &maint_st) != 0) {
        if (errno != ENOENT) {
            ctx->state = MAINT_RECOVERING;
            test_event("maintenance_blocked_dir_probe_error");
            return true;
        }
        if (maintenance_obligation_established(ctx)) {
            ctx->state = MAINT_RECOVERING;
            test_event("maintenance_blocked_dir_missing_with_obligation");
            return true;
        }
        ctx->state = MAINT_RUNNING;
        ctx->ack_written = false;
        test_event("maintenance_running_no_dir");
        return false;
    }
    if (!S_ISDIR(maint_st.st_mode)) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_dir_object_type");
        return true;
    }
    if (access(cfg->maintenance_dir, R_OK | W_OK) != 0) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_dir_inaccessible");
        return true;
    }
    if (join_path(ack_path, sizeof(ack_path), cfg->maintenance_dir, "pause.ack") != 0 ||
        join_path(resume_path, sizeof(resume_path), cfg->maintenance_dir, "resume.request") != 0) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_path_join_fail");
        return true;
    }

    if (load_pause_request(cfg, &pause_req, &pause_exists) == false) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_pause_parse");
        return true;
    }

    if (pause_exists) {
        if (!ctx->ack_written ||
            strcmp(ctx->active_request_id, pause_req.request_id) != 0 ||
            strcmp(ctx->active_nonce, pause_req.nonce) != 0) {
            (void)copy_str(ctx->active_request_id, sizeof(ctx->active_request_id), pause_req.request_id);
            (void)copy_str(ctx->active_nonce, sizeof(ctx->active_nonce), pause_req.nonce);
            ctx->ack_written = false;
            ctx->state = MAINT_PAUSE_REQUESTED;
        }
        if (!g_runner_active && !ctx->ack_written) {
            if (ctx->ack_sequence == ULONG_MAX) {
                ctx->state = MAINT_RECOVERING;
                test_event("maintenance_blocked_ack_overflow");
                return true;
            }
            ctx->ack_sequence++;
            if (!write_pause_ack(cfg, ctx)) {
                ctx->state = MAINT_RECOVERING;
                test_event("maintenance_blocked_ack_publish_fail");
                return true;
            }
            ctx->ack_written = true;
            ctx->state = MAINT_PAUSED;
        } else if (ctx->ack_written) {
            ctx->state = MAINT_PAUSED;
        }
        if (ctx->ack_written) {
            if (load_resume_request(cfg, &resume_req, &resume_exists) == false) {
                ctx->state = MAINT_RECOVERING;
                test_event("maintenance_blocked_resume_parse");
                return true;
            }
            if (resume_exists &&
                strcmp(resume_req.request_id, ctx->active_request_id) == 0 &&
                strcmp(resume_req.nonce, ctx->active_nonce) == 0 &&
                strcmp(resume_req.guest_instance_id, ctx->guest_instance_id) == 0) {
                if (!clear_maintenance_controls(cfg)) {
                    ctx->state = MAINT_RECOVERING;
                    test_event("maintenance_blocked_cleanup_fail");
                    return true;
                }
                ctx->ack_written = false;
                ctx->active_request_id[0] = '\0';
                ctx->active_nonce[0] = '\0';
                ctx->state = MAINT_RUNNING;
                test_event("maintenance_running_released");
                return false;
            }
        }
        test_event("maintenance_blocked_pause_active");
        return true;
    }

    if (!control_entry_exists_strict(ack_path, &ack_file_exists)) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_ack_probe_error");
        return true;
    }
    if (!ctx->ack_written) {
        if (ack_file_exists) {
            ctx->state = MAINT_RECOVERING;
            test_event("maintenance_blocked_orphan_ack");
            return true;
        }
        if (load_resume_request(cfg, &resume_req, &resume_exists) == false) {
            ctx->state = MAINT_RECOVERING;
            test_event("maintenance_blocked_resume_parse_without_pause");
            return true;
        }
        if (resume_exists) {
            ctx->state = MAINT_RECOVERING;
            test_event("maintenance_blocked_orphan_resume");
            return true;
        }
        ctx->state = MAINT_RUNNING;
        test_event("maintenance_running_clear");
        return false;
    }

    if (load_resume_request(cfg, &resume_req, &resume_exists) == false) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_resume_parse_with_ack");
        return true;
    }
    if (!resume_exists) {
        ctx->state = MAINT_PAUSED;
        test_event("maintenance_blocked_waiting_resume");
        return true;
    }
    if (strcmp(resume_req.request_id, ctx->active_request_id) != 0 ||
        strcmp(resume_req.nonce, ctx->active_nonce) != 0 ||
        strcmp(resume_req.guest_instance_id, ctx->guest_instance_id) != 0) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_resume_mismatch");
        return true;
    }
    if (!clear_maintenance_controls(cfg)) {
        ctx->state = MAINT_RECOVERING;
        test_event("maintenance_blocked_cleanup_fail");
        return true;
    }
    ctx->ack_written = false;
    ctx->active_request_id[0] = '\0';
    ctx->active_nonce[0] = '\0';
    ctx->state = MAINT_RUNNING;
    test_event("maintenance_running_released");
    return false;
}

static bool parse_request_filename(const char *name, char *request_id, size_t request_id_cap) {
    const char *prefix = "request_";
    const char *suffix = ".req";
    size_t name_len = strlen(name);
    size_t prefix_len = strlen(prefix);
    size_t suffix_len = strlen(suffix);
    size_t id_len = 0U;
    if (name_len <= prefix_len + suffix_len) {
        return false;
    }
    if (strncmp(name, prefix, prefix_len) != 0) {
        return false;
    }
    if (strcmp(name + name_len - suffix_len, suffix) != 0) {
        return false;
    }
    if (strstr(name, ".tmp") != NULL) {
        return false;
    }
    id_len = name_len - prefix_len - suffix_len;
    if (id_len + 1U > request_id_cap) {
        return false;
    }
    memcpy(request_id, name + prefix_len, id_len);
    request_id[id_len] = '\0';
    return is_safe_request_id(request_id);
}

static int process_one_request(const AgentConfig *cfg, MaintenanceContext *ctx, const char *request_name, const char *request_id) {
    char claimed_path[384];
    char ready_path[384];
    char processed_ok_path[384];
    char processed_fail_path[384];
    char runner_cmd[512];
    int rc = 1;
    if (snprintf(ready_path, sizeof(ready_path), "%s/%s", cfg->incoming, request_name) <= 0 ||
        snprintf(claimed_path, sizeof(claimed_path), "%s/claimed_%s.req", cfg->incoming, request_id) <= 0 ||
        snprintf(
            processed_ok_path,
            sizeof(processed_ok_path),
            "%s/request_%s.req.done", cfg->processed,
            request_id) <= 0 ||
        snprintf(
            processed_fail_path,
            sizeof(processed_fail_path),
            "%s/request_%s.req.rejected", cfg->processed,
            request_id) <= 0) {
        return 1;
    }

    if (maintenance_should_block_claims(cfg, ctx)) {
        return 1;
    }

    if (access(processed_ok_path, F_OK) == 0 || access(processed_fail_path, F_OK) == 0) {
        (void)rename(ready_path, processed_fail_path);
        return 1;
    }

    if (rename(ready_path, claimed_path) != 0) {
        return 1;
    }
    test_event("request_claimed");

    if (snprintf(runner_cmd, sizeof(runner_cmd), "%s claimed_%s.req", cfg->runner, request_id) <= 0) {
        (void)rename(claimed_path, processed_fail_path);
        return 1;
    }

    g_runner_active = true;
    test_event("runner_launch");
    rc = system(runner_cmd);
    g_runner_active = false;
    if (rc == 0) {
        (void)rename(claimed_path, processed_ok_path);
    } else {
        (void)rename(claimed_path, processed_fail_path);
    }
    return rc;
}

int main(int argc, char **argv) {
    AgentConfig cfg;
    MaintenanceContext maint_ctx;
    (void)argv;
    g_workbench_mode = is_workbench_launch(argc);
    agent_info("OS4TB_AGENT=STARTING");

    (void)signal(SIGINT, on_signal);
    (void)signal(SIGTERM, on_signal);

    memset(&cfg, 0, sizeof(cfg));
    memset(&maint_ctx, 0, sizeof(maint_ctx));
    (void)copy_str(cfg.incoming, sizeof(cfg.incoming), env_or_default("OS4TB_INCOMING_PATH", OS4TB_INCOMING_DIR));
    (void)copy_str(cfg.processed, sizeof(cfg.processed), env_or_default("OS4TB_PROCESSED_PATH", OS4TB_PROCESSED_DIR));
    (void)copy_str(cfg.runner, sizeof(cfg.runner), env_or_default("OS4TB_RUNNER_PATH_OVERRIDE", OS4TB_RUNNER_PATH));
    (void)copy_str(cfg.maintenance_dir, sizeof(cfg.maintenance_dir), env_or_default("OS4TB_MAINTENANCE_DIR", OS4TB_MAINTENANCE_DIR));
    cfg.poll_interval = (unsigned int)atoi(env_or_default("OS4TB_POLL_INTERVAL_SECONDS", "1"));
    if (cfg.poll_interval == 0U) {
        cfg.poll_interval = 1U;
    }
    if (snprintf(maint_ctx.guest_instance_id, sizeof(maint_ctx.guest_instance_id), "inst-%ld-%ld",
                 (long)time(NULL), (long)getpid()) <= 0) {
        return 1;
    }
    maint_ctx.state = MAINT_RUNNING;

    if (access(cfg.incoming, R_OK | W_OK) != 0) {
        agent_errorf("incoming inaccessible", cfg.incoming);
        return 1;
    }
    if (access(cfg.processed, R_OK | W_OK) != 0) {
        agent_errorf("processed inaccessible", cfg.processed);
        return 1;
    }
    {
        struct stat maint_st;
        if (stat(cfg.maintenance_dir, &maint_st) == 0) {
            if (!S_ISDIR(maint_st.st_mode)) {
                agent_errorf("maintenance invalid object", cfg.maintenance_dir);
                return 1;
            }
            if (access(cfg.maintenance_dir, R_OK | W_OK) != 0) {
                agent_errorf("maintenance inaccessible", cfg.maintenance_dir);
                return 1;
            }
        } else if (errno != ENOENT) {
            agent_errorf("maintenance stat error", cfg.maintenance_dir);
            return 1;
        }
    }

    agent_info("OS4TB_AGENT=RUNNING");
    while (!g_stop) {
        DIR *dir = opendir(cfg.incoming);
        struct dirent *ent = NULL;
        if (dir == NULL) {
            sleep(cfg.poll_interval);
            continue;
        }
        if (maintenance_should_block_claims(&cfg, &maint_ctx)) {
            closedir(dir);
            sleep(cfg.poll_interval);
            continue;
        }
        while (!g_stop && (ent = readdir(dir)) != NULL) {
            char request_id[80];
            if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) {
                continue;
            }
            if (!parse_request_filename(ent->d_name, request_id, sizeof(request_id))) {
                continue;
            }
            (void)process_one_request(&cfg, &maint_ctx, ent->d_name, request_id);
        }
        closedir(dir);
        sleep(cfg.poll_interval);
    }

    agent_info("OS4TB_AGENT=STOPPED");
    return 0;
}
