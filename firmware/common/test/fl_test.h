/*
 * Unity runner that records every test case with its plan requirement and decision records.
 *
 * FL_TEST(fn, "P2-R01", "0023,0012") runs `fn` with Unity and, when the environment variable
 * FL_TEST_RESULTS_DIR is set, appends one JSON line per case to <dir>/<suite>.jsonl.
 * tools/test-report reads those lines next to pytest's results, so C and Python tests are
 * reported together (decision 0022).
 */
#ifndef FL_TEST_H
#define FL_TEST_H

#include "unity.h"

/* fl_test.c defines FL_TEST_LIBRARY; every suite defines FL_SUITE through the build. */
#if !defined(FL_SUITE) && !defined(FL_TEST_LIBRARY)
#error "FL_SUITE must name the test executable"
#endif
#ifndef FL_TEST_FILE
#define FL_TEST_FILE __FILE__
#endif

void fl_test_begin(const char *suite, const char *file);
void fl_test_run(UnityTestFunction fn, const char *name, int line, const char *req,
                 const char *decisions);
int fl_test_end(void);

#define FL_BEGIN() fl_test_begin(FL_SUITE, FL_TEST_FILE)
#define FL_TEST(fn, req, decisions) fl_test_run(fn, #fn, __LINE__, req, decisions)
#define FL_END() fl_test_end()

/* Absolute path of the repository, set by the build, for reading protocol/test-vectors. */
#ifndef FL_REPO_DIR
#error "FL_REPO_DIR must point at the repository root"
#endif

/* Reads a whole file into a NUL-terminated heap buffer; fails the test if it cannot. */
char *fl_test_read_file(const char *repo_relative_path);

/* Parses lowercase or uppercase hex into `out`; returns the byte count, or -1. */
int fl_test_unhex(const char *hex, unsigned char *out, int cap);

#endif /* FL_TEST_H */
