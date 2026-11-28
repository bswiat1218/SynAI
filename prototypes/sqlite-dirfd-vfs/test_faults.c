/* Test-only deterministic libc fault injection for dirfd_vfs.c.
 *
 * Linked only into dirfd_vfs_faults.so with GNU ld --wrap, so the unmodified
 * VFS object calls these wrappers instead of libc. It is never part of
 * dirfd_vfs.so. Failures are injected without touching the kernel or storage.
 */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <sqlite3ext.h>
static SQLITE_EXTENSION_INIT1
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>

#define REGION 32768
#define SHM_GROW_BYTE 129LL /* SHM_BASE (120) + SQLITE_SHM_NLOCK (8) + 1 */
#define PENDING_LOCK_BYTE 0x40000000LL
#define MAIN_FLAGS (SQLITE_OPEN_MAIN_DB | SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE)
#define SHM_SHARED_LOCK (SQLITE_SHM_LOCK | SQLITE_SHM_SHARED)
#define SHM_SHARED_UNLOCK (SQLITE_SHM_UNLOCK | SQLITE_SHM_SHARED)

int sqlite3_dirfdvfs_init(sqlite3 *db, char **error, const sqlite3_api_routines *api);
int sqlite3_dirfdvfsfaults_init(sqlite3 *db, char **error, const sqlite3_api_routines *api);

enum { FAULT_FALLOCATE, FAULT_FSYNC, FAULT_FDATASYNC, FAULT_UNLOCK, FAULT_MUNMAP, FAULT_KINDS };
static const char *const fault_names[FAULT_KINDS] = {
    "fallocate", "fsync", "fdatasync", "unlock", "munmap"
};

typedef struct {
    int skip;            /* matching calls allowed through first */
    int remaining;       /* failures still to inject; -1 until disarmed */
    int error;           /* errno reported by an injected failure */
    long long selector;  /* unlock: lock start; sync: 0 file, 1 directory; -1 any */
    long long hits;      /* failures injected since the last arm */
} Fault;

static Fault faults[FAULT_KINDS];
static pthread_mutex_t fault_guard = PTHREAD_MUTEX_INITIALIZER;

static int inject(int kind, long long selector) {
    int error = 0;
    pthread_mutex_lock(&fault_guard);
    Fault *fault = &faults[kind];
    if (fault->remaining != 0 && (fault->selector < 0 || fault->selector == selector)) {
        if (fault->skip > 0) {
            fault->skip--;
        } else {
            if (fault->remaining > 0)
                fault->remaining--;
            fault->hits++;
            error = fault->error;
        }
    }
    pthread_mutex_unlock(&fault_guard);
    return error;
}

static void arm(int kind, int skip, int remaining, int error, long long selector) {
    pthread_mutex_lock(&fault_guard);
    faults[kind] = (Fault){.skip = skip, .remaining = remaining, .error = error,
                           .selector = selector, .hits = 0};
    pthread_mutex_unlock(&fault_guard);
}

static void disarm_all(void) {
    pthread_mutex_lock(&fault_guard);
    for (int i = 0; i < FAULT_KINDS; ++i)
        faults[i].remaining = 0;
    pthread_mutex_unlock(&fault_guard);
}

static long long hits(int kind) {
    pthread_mutex_lock(&fault_guard);
    long long value = faults[kind].hits;
    pthread_mutex_unlock(&fault_guard);
    return value;
}

static long long descriptor_kind(int fd) {
    struct stat st;
    if (fstat(fd, &st) < 0)
        return 2;
    return S_ISDIR(st.st_mode) ? 1 : 0;
}

/* ------------------------------------------------------------ wrappers */

int __real_fsync(int fd);
int __wrap_fsync(int fd);
int __wrap_fsync(int fd) {
    int error = inject(FAULT_FSYNC, descriptor_kind(fd));
    if (error) {
        errno = error;
        return -1;
    }
    return __real_fsync(fd);
}

int __real_fdatasync(int fd);
int __wrap_fdatasync(int fd);
int __wrap_fdatasync(int fd) {
    int error = inject(FAULT_FDATASYNC, descriptor_kind(fd));
    if (error) {
        errno = error;
        return -1;
    }
    return __real_fdatasync(fd);
}

/* With 64-bit offsets glibc binds fallocate/fcntl to their *64 symbols;
   both spellings are wrapped so either binding is intercepted. */
#define FALLOCATE_WRAPPER(symbol)                                              \
    int __real_##symbol(int fd, int mode, off_t offset, off_t length);         \
    int __wrap_##symbol(int fd, int mode, off_t offset, off_t length);         \
    int __wrap_##symbol(int fd, int mode, off_t offset, off_t length) {        \
        int error = inject(FAULT_FALLOCATE, -1);                               \
        if (error) {                                                           \
            errno = error;                                                     \
            return -1;                                                         \
        }                                                                      \
        return __real_##symbol(fd, mode, offset, length);                     \
    }
FALLOCATE_WRAPPER(fallocate)
FALLOCATE_WRAPPER(fallocate64)

static int lock_command(int cmd) {
    return cmd == F_SETLK || cmd == F_SETLKW || cmd == F_GETLK ||
           cmd == F_OFD_SETLK || cmd == F_OFD_SETLKW || cmd == F_OFD_GETLK;
}

#define FCNTL_WRAPPER(symbol)                                                  \
    int __real_##symbol(int fd, int cmd, ...);                                 \
    int __wrap_##symbol(int fd, int cmd, ...);                                 \
    int __wrap_##symbol(int fd, int cmd, ...) {                                \
        va_list arguments;                                                     \
        va_start(arguments, cmd);                                              \
        if (lock_command(cmd)) {                                               \
            struct flock *lock = va_arg(arguments, struct flock *);            \
            va_end(arguments);                                                 \
            if (cmd == F_OFD_SETLK && lock->l_type == F_UNLCK) {               \
                int error = inject(FAULT_UNLOCK, (long long)lock->l_start);    \
                if (error) {                                                   \
                    errno = error;                                             \
                    return -1;                                                 \
                }                                                              \
            }                                                                  \
            return __real_##symbol(fd, cmd, lock);                             \
        }                                                                      \
        if (cmd == F_GETFL || cmd == F_GETFD) {                                \
            va_end(arguments);                                                 \
            return __real_##symbol(fd, cmd);                                   \
        }                                                                      \
        int value = va_arg(arguments, int);                                    \
        va_end(arguments);                                                     \
        return __real_##symbol(fd, cmd, value);                                \
    }
FCNTL_WRAPPER(fcntl)
FCNTL_WRAPPER(fcntl64)

int __real_munmap(void *address, size_t length);
int __wrap_munmap(void *address, size_t length);
int __wrap_munmap(void *address, size_t length) {
    int error = inject(FAULT_MUNMAP, -1);
    if (error) {
        errno = error;
        return -1;
    }
    return __real_munmap(address, length);
}

/* --------------------------------------------------------- SQL control */

static int fault_kind(const unsigned char *name) {
    if (!name)
        return -1;
    for (int i = 0; i < FAULT_KINDS; ++i) {
        if (strcmp((const char *)name, fault_names[i]) == 0)
            return i;
    }
    return -1;
}

static void sql_arm(sqlite3_context *context, int argc, sqlite3_value **argv) {
    (void)argc;
    int kind = fault_kind(sqlite3_value_text(argv[0]));
    sqlite3_int64 skip = sqlite3_value_int64(argv[1]);
    sqlite3_int64 remaining = sqlite3_value_int64(argv[2]);
    sqlite3_int64 error = sqlite3_value_int64(argv[3]);
    sqlite3_int64 selector = sqlite3_value_int64(argv[4]);
    if (kind < 0 || skip < 0 || skip > INT_MAX || remaining < -1 || remaining > INT_MAX ||
        error <= 0 || error > 4095 || selector < -1) {
        sqlite3_result_error(context, "invalid fault specification", -1);
        return;
    }
    arm(kind, (int)skip, (int)remaining, (int)error, (long long)selector);
    sqlite3_result_null(context);
}

static void sql_disarm(sqlite3_context *context, int argc, sqlite3_value **argv) {
    (void)argc;
    (void)argv;
    disarm_all();
    sqlite3_result_null(context);
}

static void sql_hits(sqlite3_context *context, int argc, sqlite3_value **argv) {
    (void)argc;
    int kind = fault_kind(sqlite3_value_text(argv[0]));
    if (kind < 0) {
        sqlite3_result_error(context, "unknown fault kind", -1);
        return;
    }
    sqlite3_result_int64(context, (sqlite3_int64)hits(kind));
}

/* ----------------------------------------------------------- C probe */

static int mapping_count(const char *suffix) {
    FILE *maps = fopen("/proc/self/maps", "re");
    if (!maps)
        return -1;
    char line[4096];
    int count = 0;
    size_t wanted = strlen(suffix);
    while (fgets(line, sizeof(line), maps)) {
        size_t length = strlen(line);
        if (length && line[length - 1] == '\n')
            line[--length] = 0;
        /* A mapping that survives deletion of its file must still count. */
        static const char deleted[] = " (deleted)";
        if (length >= sizeof(deleted) - 1
            && strcmp(line + length - (sizeof(deleted) - 1), deleted) == 0)
            line[length -= sizeof(deleted) - 1] = 0;
        if (length >= wanted && strcmp(line + length - wanted, suffix) == 0)
            count++;
    }
    fclose(maps);
    return count;
}

#define REQUIRE(condition) do { \
    if (!(condition)) { failure = #condition; goto cleanup; } \
} while (0)

static void fault_probe(sqlite3_context *context, int argc, sqlite3_value **argv) {
    (void)argc;
    const char *failure = NULL;
    sqlite3_vfs *vfs = sqlite3_vfs_find("dirfd_prototype");
    sqlite3_file *a = NULL, *b = NULL;
    void volatile *map = NULL, *other = NULL;
    struct stat st;
    sqlite3_int64 root = sqlite3_value_int64(argv[0]);
    disarm_all();
    REQUIRE(sqlite3_value_type(argv[0]) == SQLITE_INTEGER && root >= 0 && root <= INT_MAX);
    REQUIRE(vfs != NULL);
    a = sqlite3_malloc(vfs->szOsFile);
    b = sqlite3_malloc(vfs->szOsFile);
    if (a)
        memset(a, 0, (size_t)vfs->szOsFile);
    if (b)
        memset(b, 0, (size_t)vfs->szOsFile);
    REQUIRE(a && b);

    /* 1. Allocation failure publishes no pointer, does not latch, and retries. */
    REQUIRE(vfs->xOpen(vfs, "alloc.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    arm(FAULT_FALLOCATE, 0, -1, ENOSPC, -1);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMSIZE);
    REQUIRE(map == NULL);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMSIZE);
    REQUIRE(map == NULL && hits(FAULT_FALLOCATE) == 2);
    REQUIRE(mapping_count("/alloc.db-shm") == 0);
    disarm_all();
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_OK && map != NULL);
    REQUIRE(fstatat((int)root, "alloc.db-shm", &st, AT_SYMLINK_NOFOLLOW) == 0);
    REQUIRE(st.st_size >= REGION && st.st_blocks * 512 >= REGION);
    ((volatile unsigned char *)map)[7] = 41;
    arm(FAULT_FALLOCATE, 0, 1, EDQUOT, -1);
    REQUIRE(a->pMethods->xShmMap(a, 1, REGION, 1, &other) == SQLITE_IOERR_SHMSIZE);
    REQUIRE(other == NULL && hits(FAULT_FALLOCATE) == 1);
    REQUIRE(((volatile unsigned char *)map)[7] == 41);
    REQUIRE(mapping_count("/alloc.db-shm") == 1);
    REQUIRE(a->pMethods->xShmMap(a, 1, REGION, 1, &other) == SQLITE_OK && other != NULL);
    REQUIRE(a->pMethods->xShmLock(a, 0, 1, SHM_SHARED_LOCK) == SQLITE_OK);
    REQUIRE(a->pMethods->xShmLock(a, 0, 1, SHM_SHARED_UNLOCK) == SQLITE_OK);
    REQUIRE(a->pMethods->xShmUnmap(a, 1) == SQLITE_OK);
    REQUIRE(mapping_count("/alloc.db-shm") == 0);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(vfs->xDelete(vfs, "alloc.db", 0) == SQLITE_OK);

    /* 2. An unconfirmed growth unlock latches the connection and still
          excludes peers until the descriptor is actually released. */
    REQUIRE(vfs->xOpen(vfs, "unlock.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(vfs->xOpen(vfs, "unlock.db", b, MAIN_FLAGS, NULL) == SQLITE_OK);
    arm(FAULT_UNLOCK, 0, 1, EIO, SHM_GROW_BYTE);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMLOCK);
    REQUIRE(map == NULL && hits(FAULT_UNLOCK) == 1);
    REQUIRE(mapping_count("/unlock.db-shm") == 0);
    disarm_all();
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMLOCK);
    REQUIRE(map == NULL);
    REQUIRE(a->pMethods->xShmLock(a, 0, 1, SHM_SHARED_LOCK) == SQLITE_IOERR_SHMLOCK);
    REQUIRE(a->pMethods->xShmLock(a, 0, 1, SHM_SHARED_UNLOCK) == SQLITE_OK);
    REQUIRE(b->pMethods->xShmMap(b, 0, REGION, 1, &other) == SQLITE_BUSY && other == NULL);
    REQUIRE(a->pMethods->xShmUnmap(a, 0) == SQLITE_OK);
    REQUIRE(b->pMethods->xShmMap(b, 0, REGION, 1, &other) == SQLITE_OK && other != NULL);
    REQUIRE(b->pMethods->xShmUnmap(b, 1) == SQLITE_OK);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(b->pMethods->xClose(b) == SQLITE_OK);
    REQUIRE(vfs->xDelete(vfs, "unlock.db", 0) == SQLITE_OK);

    /* 3. If the tentative mapping cannot be unmapped either, it is retained
          and released by the next unmap instead of leaking silently. */
    REQUIRE(vfs->xOpen(vfs, "retain.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    arm(FAULT_UNLOCK, 0, 1, EIO, SHM_GROW_BYTE);
    arm(FAULT_MUNMAP, 0, 1, EINVAL, -1);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMLOCK);
    REQUIRE(map == NULL && hits(FAULT_UNLOCK) == 1 && hits(FAULT_MUNMAP) == 1);
    REQUIRE(mapping_count("/retain.db-shm") == 1);
    REQUIRE(a->pMethods->xShmUnmap(a, 0) == SQLITE_OK);
    REQUIRE(mapping_count("/retain.db-shm") == 0);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(vfs->xOpen(vfs, "retain.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 0, &map) == SQLITE_OK && map == NULL);
    REQUIRE(a->pMethods->xShmUnmap(a, 1) == SQLITE_OK);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(vfs->xDelete(vfs, "retain.db", 0) == SQLITE_OK);

    /* 4. munmap failure is reported on every attempt, never as release, and
          the connection cannot obtain or reuse shared-memory authority. */
    REQUIRE(vfs->xOpen(vfs, "unmap.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_OK && map != NULL);
    arm(FAULT_MUNMAP, 0, -1, EINVAL, -1);
    REQUIRE(a->pMethods->xShmUnmap(a, 0) == SQLITE_IOERR_SHMMAP);
    REQUIRE(mapping_count("/unmap.db-shm") == 1);
    REQUIRE(a->pMethods->xShmUnmap(a, 0) == SQLITE_IOERR_SHMMAP);
    REQUIRE(hits(FAULT_MUNMAP) == 2);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 0, &map) == SQLITE_IOERR_SHMMAP);
    REQUIRE(map == NULL);
    disarm_all();
    REQUIRE(a->pMethods->xShmUnmap(a, 0) == SQLITE_OK);
    REQUIRE(mapping_count("/unmap.db-shm") == 0);
    REQUIRE(a->pMethods->xShmMap(a, 0, REGION, 1, &map) == SQLITE_IOERR_SHMMAP);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(vfs->xOpen(vfs, "unmap.db", b, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(b->pMethods->xShmMap(b, 0, REGION, 0, &other) == SQLITE_OK && other == NULL);
    REQUIRE(b->pMethods->xShmUnmap(b, 1) == SQLITE_OK);
    REQUIRE(b->pMethods->xClose(b) == SQLITE_OK);
    REQUIRE(vfs->xDelete(vfs, "unmap.db", 0) == SQLITE_OK);

    /* 5. fsync, fdatasync and owed directory-fsync failures are reported and
          a failed directory sync stays owed until it succeeds. */
    REQUIRE(vfs->xOpen(vfs, "sync.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(a->pMethods->xWrite(a, "x", 1, 0) == SQLITE_OK);
    arm(FAULT_FSYNC, 0, 1, EIO, 0);
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_FULL) == SQLITE_IOERR_FSYNC);
    REQUIRE(hits(FAULT_FSYNC) == 1);
    arm(FAULT_FDATASYNC, 0, 1, EIO, 0);
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_NORMAL | SQLITE_SYNC_DATAONLY) == SQLITE_IOERR_FSYNC);
    REQUIRE(hits(FAULT_FDATASYNC) == 1);
    arm(FAULT_FSYNC, 0, -1, EIO, 1);
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_FULL) == SQLITE_IOERR_DIR_FSYNC);
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_FULL) == SQLITE_IOERR_DIR_FSYNC);
    REQUIRE(hits(FAULT_FSYNC) == 2);
    disarm_all();
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_FULL) == SQLITE_OK);
    arm(FAULT_FSYNC, 0, -1, EIO, 1);
    REQUIRE(a->pMethods->xSync(a, SQLITE_SYNC_FULL) == SQLITE_OK);
    REQUIRE(hits(FAULT_FSYNC) == 0);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    arm(FAULT_FSYNC, 0, 1, EIO, 1);
    REQUIRE(vfs->xDelete(vfs, "sync.db", 1) == SQLITE_IOERR_DIR_FSYNC);
    REQUIRE(hits(FAULT_FSYNC) == 1);
    REQUIRE(fstatat((int)root, "sync.db", &st, AT_SYMLINK_NOFOLLOW) < 0 && errno == ENOENT);
    disarm_all();

    /* 6. A failed database-lock release keeps exclusion until a full unlock. */
    REQUIRE(vfs->xOpen(vfs, "lock.db", a, MAIN_FLAGS, NULL) == SQLITE_OK);
    REQUIRE(vfs->xOpen(vfs, "lock.db", b, MAIN_FLAGS, NULL) == SQLITE_OK);
    arm(FAULT_UNLOCK, 0, 1, EIO, PENDING_LOCK_BYTE);
    REQUIRE(a->pMethods->xLock(a, SQLITE_LOCK_SHARED) == SQLITE_IOERR_UNLOCK);
    REQUIRE(hits(FAULT_UNLOCK) == 1);
    REQUIRE(b->pMethods->xLock(b, SQLITE_LOCK_SHARED) == SQLITE_OK);
    REQUIRE(b->pMethods->xLock(b, SQLITE_LOCK_RESERVED) == SQLITE_OK);
    REQUIRE(b->pMethods->xLock(b, SQLITE_LOCK_EXCLUSIVE) == SQLITE_BUSY);
    REQUIRE(a->pMethods->xUnlock(a, SQLITE_LOCK_NONE) == SQLITE_OK);
    REQUIRE(b->pMethods->xLock(b, SQLITE_LOCK_EXCLUSIVE) == SQLITE_OK);
    arm(FAULT_UNLOCK, 0, 1, EIO, PENDING_LOCK_BYTE);
    REQUIRE(b->pMethods->xUnlock(b, SQLITE_LOCK_NONE) == SQLITE_IOERR_UNLOCK);
    REQUIRE(hits(FAULT_UNLOCK) == 1);
    REQUIRE(a->pMethods->xLock(a, SQLITE_LOCK_SHARED) == SQLITE_BUSY);
    REQUIRE(b->pMethods->xUnlock(b, SQLITE_LOCK_NONE) == SQLITE_OK);
    REQUIRE(a->pMethods->xLock(a, SQLITE_LOCK_SHARED) == SQLITE_OK);
    REQUIRE(a->pMethods->xUnlock(a, SQLITE_LOCK_NONE) == SQLITE_OK);
    REQUIRE(a->pMethods->xClose(a) == SQLITE_OK);
    REQUIRE(b->pMethods->xClose(b) == SQLITE_OK);
    REQUIRE(vfs->xDelete(vfs, "lock.db", 0) == SQLITE_OK);
cleanup:
    disarm_all();
    if (a && a->pMethods)
        a->pMethods->xClose(a);
    if (b && b->pMethods)
        b->pMethods->xClose(b);
    sqlite3_free(a);
    sqlite3_free(b);
    if (failure)
        sqlite3_result_error(context, failure, -1);
    else
        sqlite3_result_text(context, "allocation/unlock/munmap/fsync faults OK", -1, SQLITE_STATIC);
}

int sqlite3_dirfdvfsfaults_init(sqlite3 *db, char **error,
                                const sqlite3_api_routines *api) {
    SQLITE_EXTENSION_INIT2(api);
    int rc = sqlite3_dirfdvfs_init(db, error, api);
    if (rc != SQLITE_OK && rc != SQLITE_OK_LOAD_PERMANENTLY)
        return rc;
    int flags = SQLITE_UTF8 | SQLITE_DIRECTONLY;
    if (sqlite3_create_function(db, "dirfd_fault_arm", 5, flags, NULL, sql_arm, NULL, NULL) != SQLITE_OK ||
        sqlite3_create_function(db, "dirfd_fault_disarm", 0, flags, NULL, sql_disarm, NULL, NULL) != SQLITE_OK ||
        sqlite3_create_function(db, "dirfd_fault_hits", 1, flags, NULL, sql_hits, NULL, NULL) != SQLITE_OK ||
        sqlite3_create_function(db, "dirfd_vfs_fault_probe", 1, flags, NULL, fault_probe, NULL, NULL) != SQLITE_OK)
        return SQLITE_ERROR;
    return rc;
}
