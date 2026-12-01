#define FL_TEST_LIBRARY
#include "fl_test.h"

#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static FILE *results;
static const char *suite_name;
static const char *suite_file;

void setUp(void) {}
void tearDown(void) {}

void fl_test_begin(const char *suite, const char *file)
{
    suite_name = suite;
    suite_file = file;
    const char *dir = getenv("FL_TEST_RESULTS_DIR");
    if (dir != NULL && dir[0] != '\0') {
        /* Every suite may create the directory; EEXIST is fine, also when suites run in parallel. */
        if (mkdir(dir, 0777) != 0 && errno != EEXIST) {
            fprintf(stderr, "cannot create %s\n", dir);
            exit(2);
        }
        char path[1024];
        snprintf(path, sizeof(path), "%s/%s.jsonl", dir, suite);
        results = fopen(path, "w");
        if (results == NULL) {
            fprintf(stderr, "cannot write %s\n", path);
            exit(2);
        }
    }
    UnityBegin(file);
}

static void write_list(const char *items)
{
    fputc('[', results);
    const char *p = items;
    bool first = true;
    while (*p != '\0') {
        const char *end = strchr(p, ',');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        if (len > 0) {
            fprintf(results, "%s\"%.*s\"", first ? "" : ", ", (int)len, p);
            first = false;
        }
        p += len + (end ? 1 : 0);
    }
    fputc(']', results);
}

void fl_test_run(UnityTestFunction fn, const char *name, int line, const char *req,
                 const char *decisions)
{
    UNITY_COUNTER_TYPE failures = Unity.TestFailures;
    UNITY_COUNTER_TYPE ignores = Unity.TestIgnores;
    UnityDefaultTestRun(fn, name, line);
    if (results == NULL) {
        return;
    }
    const char *outcome = Unity.TestFailures != failures  ? "failed"
                          : Unity.TestIgnores != ignores ? "skipped"
                                                         : "passed";
    fprintf(results, "{\"nodeid\": \"%s::%s\", \"suite\": \"%s\", \"outcome\": \"%s\", \"req\": ",
            suite_file, name, suite_name, outcome);
    write_list(req);
    fputs(", \"decision\": ", results);
    write_list(decisions);
    /* CMake names each suite p<phase>_<name>, including the Phase 3 suites. */
    fprintf(results, ", \"phase\": [\"phase%lu\"]}\n", strtoul(suite_name + 1, NULL, 10));
    fflush(results);
}

int fl_test_end(void)
{
    int failures = UnityEnd();
    if (results != NULL) {
        fclose(results);
        results = NULL;
    }
    return failures;
}

char *fl_test_read_file(const char *repo_relative_path)
{
    char path[1024];
    snprintf(path, sizeof(path), "%s/%s", FL_REPO_DIR, repo_relative_path);
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        TEST_FAIL_MESSAGE(path);
    }
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buf = malloc((size_t)size + 1);
    TEST_ASSERT_NOT_NULL(buf);
    size_t n = fread(buf, 1, (size_t)size, f);
    fclose(f);
    buf[n] = '\0';
    return buf;
}

static int nibble(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

int fl_test_unhex(const char *hex, unsigned char *out, int cap)
{
    size_t len = strlen(hex);
    if (len % 2 != 0 || (int)(len / 2) > cap) {
        return -1;
    }
    for (size_t i = 0; i < len; i += 2) {
        int hi = nibble(hex[i]);
        int lo = nibble(hex[i + 1]);
        if (hi < 0 || lo < 0) {
            return -1;
        }
        out[i / 2] = (unsigned char)(hi * 16 + lo);
    }
    return (int)(len / 2);
}
