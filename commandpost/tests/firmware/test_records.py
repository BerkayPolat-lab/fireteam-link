"""Exercise tracker record boundaries with the production formatter."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
pytestmark = [pytest.mark.phase3, pytest.mark.req("P3-R11")]


def test_long_records_remain_complete_and_oversize_records_fail_cleanly(tmp_path: Path) -> None:
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("C compiler is required for the tracker formatter regression")
    headers = tmp_path / "freertos"
    headers.mkdir()
    (headers / "FreeRTOS.h").write_text("#define portMAX_DELAY 0\n")
    (headers / "semphr.h").write_text(
        """#include <assert.h>
typedef int *SemaphoreHandle_t;
static inline SemaphoreHandle_t xSemaphoreCreateMutex(void) {
    static int locked;
    return &locked;
}
static inline void xSemaphoreTake(SemaphoreHandle_t semaphore, int timeout) {
    (void)timeout;
    assert(*semaphore == 0);
    *semaphore = 1;
}
static inline void xSemaphoreGive(SemaphoreHandle_t semaphore) {
    assert(*semaphore == 1);
    *semaphore = 0;
}
"""
    )
    harness = tmp_path / "records_harness.c"
    harness.write_text(
        r"""#include <string.h>
#include "records.h"
int main(void) {
    char long_text[901];
    char excessive_text[1201];
    memset(long_text, 'x', sizeof(long_text) - 1);
    long_text[sizeof(long_text) - 1] = '\0';
    memset(excessive_text, 'y', sizeof(excessive_text) - 1);
    excessive_text[sizeof(excessive_text) - 1] = '\0';
    records_init();
    records_emit("\"t\":\"health\",\"data\":\"%s\"", long_text);
    records_emit("\"t\":\"health\",\"data\":\"%s\"", excessive_text);
    records_emit("\"t\":\"ok\"");
    return 0;
}
"""
    )
    binary = tmp_path / "records_harness"
    subprocess.run(
        [
            compiler,
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(tmp_path),
            "-I",
            str(REPO / "firmware/tracker/main"),
            str(REPO / "firmware/tracker/main/records.c"),
            str(harness),
            "-o",
            str(binary),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    result = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
    records = [json.loads(line.removeprefix("@")) for line in result.stdout.splitlines()]
    assert records == [
        {"t": "health", "data": "x" * 900},
        {"t": "error", "what": "records", "err": "record too long"},
        {"t": "ok"},
    ]
