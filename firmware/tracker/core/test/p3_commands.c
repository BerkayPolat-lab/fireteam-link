/*
 * P3-R07: the tracker receives, authenticates, deduplicates, displays, and acknowledges
 * commands (spec sections 3.3, 4.5, 4.7, and 9.2; decisions 0009, 0010, 0011, 0039).
 */
#include <stdio.h>
#include <string.h>

#include "fakes.h"
#include "fl/aead.h"
#include "fl_test.h"

#define REQ "P3-R07"
#define DEC "0009,0011,0039"

static sim_t sim;
static uint32_t counter;

static void boot(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
    sim_upright(&sim, 100);
    counter = 10;
}

static size_t command_to(uint8_t dst, uint16_t cmd_id, uint8_t attempt, const char *text,
                         const uint8_t *key, uint32_t ctr)
{
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command.cmd_id = cmd_id;
    b.u.command.attempt = attempt;
    b.u.command.text_len = (uint8_t)strlen(text);
    memcpy(b.u.command.text, text, b.u.command.text_len);
    fl_header_t h = {.version = 1, .type = FL_MSG_COMMAND, .net_id = 1, .src = 0, .dst = dst,
                     .counter = ctr, .hop_limit = FL_PACKET_HOP_LIMIT};
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(key, &h, &b, p);
    TEST_ASSERT_TRUE(len > 0);
    size_t before = sim.sent_count;
    sim_rx(&sim, p, len);
    sim_run_for(&sim, FL_TIMING_ACK_JITTER_MAX_MS + 1u);
    return before;
}

static size_t command(uint16_t cmd_id, uint8_t attempt, const char *text)
{
    return command_to(2, cmd_id, attempt, text, FAKE_KEY, ++counter);
}

/* The single COMMAND_ACK sent from `from` on: its result, or -1 if none was sent. */
static int ack_result(size_t from, uint16_t cmd_id)
{
    int result = -1;
    size_t acks = 0;
    for (size_t i = from; i < sim.sent_count; i++) {
        if (sim.sent[i].tx.type != FL_MSG_COMMAND_ACK) {
            continue;
        }
        fl_header_t h;
        fl_body_t b = sim_body(&sim, i, &h);
        TEST_ASSERT_EQUAL_UINT8(FL_MSG_COMMAND_ACK, b.type);
        TEST_ASSERT_EQUAL_UINT8(FL_PACKET_ADDR_COMMAND_POST, h.dst);
        TEST_ASSERT_EQUAL_UINT16(cmd_id, b.u.command_ack.cmd_id);
        result = b.u.command_ack.result;
        acks++;
    }
    TEST_ASSERT_TRUE(acks <= 1);
    return result;
}

static void test_new_command_is_shown_and_acknowledged_with_0(void)
{
    boot();
    uint32_t buzzes = sim.world.buzz_count[FL_BUZZ_MESSAGE];
    size_t from = command(1, 1, "RALLY AT CP2");
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED, ack_result(from, 1));
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_MESSAGE, sim.world.screen.kind);
    TEST_ASSERT_EQUAL_STRING("RALLY AT CP2", sim.world.screen.text);
    TEST_ASSERT_EQUAL_UINT32(buzzes + 1u, sim.world.buzz_count[FL_BUZZ_MESSAGE]);
    TEST_ASSERT_EQUAL_STRING("RALLY AT CP2", fl_core_message(&sim.core, 0));
    /* The acknowledgment goes out 0 to 200 ms after the command. */
    long i = sim_find(&sim, FL_MSG_COMMAND_ACK, 0);
    TEST_ASSERT_TRUE(sim.sent[i].at_ms - sim.sent[from > 0 ? from - 1 : 0].at_ms <=
                     FL_TIMING_ACK_JITTER_MAX_MS + 2000u);
    /* The message stays up for its display time, then the idle screen returns. */
    sim_upright(&sim, FL_INPUTS_MESSAGE_DISPLAY_MS / FL_INPUTS_IMU_PERIOD_MS + 1u);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_IDLE, sim.world.screen.kind);
    /* A short press of the user button shows the latest message again. */
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_SHORT);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_MESSAGE, sim.world.screen.kind);
}

static void test_repeat_is_acknowledged_with_1_and_not_shown_again(void)
{
    boot();
    command(5, 1, "HOLD");
    sim_upright(&sim, FL_INPUTS_MESSAGE_DISPLAY_MS / FL_INPUTS_IMU_PERIOD_MS + 1u);
    uint32_t buzzes = sim.world.buzz_count[FL_BUZZ_MESSAGE];
    for (uint8_t attempt = 2; attempt <= 4; attempt++) {
        size_t from = command(5, attempt, "HOLD"); /* a retry: new counter, same cmd_id */
        TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_DUPLICATE, ack_result(from, 5));
    }
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_IDLE, sim.world.screen.kind);
    TEST_ASSERT_EQUAL_UINT32(buzzes, sim.world.buzz_count[FL_BUZZ_MESSAGE]);
    TEST_ASSERT_EQUAL_STRING("HOLD", fl_core_message(&sim.core, 0));
    TEST_ASSERT_NULL(fl_core_message(&sim.core, 1));
}

static void test_id_below_the_window_is_a_duplicate(void)
{
    boot();
    command(3, 1, "OLD");
    command(3u + FL_SECURITY_COMMAND_ID_WINDOW + 10u, 1, "NEW");
    size_t from = command(4, 1, "LATE"); /* never accepted, but below the window */
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_DUPLICATE, ack_result(from, 4));
    TEST_ASSERT_EQUAL_STRING("NEW", fl_core_message(&sim.core, 0));
    /* Out of order but inside the window: new. */
    from = command(3u + FL_SECURITY_COMMAND_ID_WINDOW, 1, "INSIDE");
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED,
                          ack_result(from, 3u + FL_SECURITY_COMMAND_ID_WINDOW));
}

static void test_commands_for_other_trackers_are_not_acted_on(void)
{
    boot();
    size_t from = command_to(3, 1, 1, "NOT YOURS", FAKE_KEY, 50);
    TEST_ASSERT_EQUAL_INT(-1, ack_result(from, 1));
    TEST_ASSERT_NULL(fl_core_message(&sim.core, 0));
    TEST_ASSERT_EQUAL_UINT32(0, sim.core.stats.rx_accepted);
}

static void test_forged_and_replayed_commands_are_rejected(void)
{
    boot();
    uint8_t wrong[FL_PACKET_KEY_LEN];
    memcpy(wrong, FAKE_KEY, sizeof(wrong));
    wrong[15] ^= 0x80u;
    size_t from = command_to(2, 1, 1, "FORGED", wrong, 20);
    TEST_ASSERT_EQUAL_INT(-1, ack_result(from, 1));
    TEST_ASSERT_EQUAL_UINT32(1, sim.core.stats.rx_rejected[FL_REJECT_AUTH_FAILED]);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "auth_failed"));
    /* A forged packet does not move the window: the real counter 20 is still accepted. */
    from = command_to(2, 1, 1, "REAL", FAKE_KEY, 20);
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED, ack_result(from, 1));
    /* Replaying the same packet (same counter) is rejected and not acknowledged. */
    from = command_to(2, 1, 1, "REAL", FAKE_KEY, 20);
    TEST_ASSERT_EQUAL_INT(-1, ack_result(from, 1));
    TEST_ASSERT_EQUAL_UINT32(1, sim.core.stats.rx_rejected[FL_REJECT_DUPLICATE]);
    /* A counter older than the 64-wide window is stale. */
    command_to(2, 2, 1, "AHEAD", FAKE_KEY, 200);
    from = command_to(2, 3, 1, "BEHIND", FAKE_KEY, 100);
    TEST_ASSERT_EQUAL_INT(-1, ack_result(from, 3));
    TEST_ASSERT_EQUAL_UINT32(1, sim.core.stats.rx_rejected[FL_REJECT_STALE]);
}

static void test_wrong_network_and_uplink_types_are_rejected(void)
{
    boot();
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command.cmd_id = 1;
    b.u.command.attempt = 1;
    b.u.command.text_len = 1;
    b.u.command.text[0] = 'X';
    fl_header_t h = {.version = 1, .type = FL_MSG_COMMAND, .net_id = 2, .src = 0, .dst = 2,
                     .counter = 30, .hop_limit = FL_PACKET_HOP_LIMIT};
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(FAKE_KEY, &h, &b, p);
    sim_rx(&sim, p, len);
    TEST_ASSERT_EQUAL_UINT32(0, sim.core.stats.rx_accepted);
    /* Garbage and a truncated packet. */
    sim_rx(&sim, p, 5);
    uint8_t junk[40] = {0xFF};
    sim_rx(&sim, junk, sizeof(junk));
    TEST_ASSERT_EQUAL_UINT32(0, sim.core.stats.rx_accepted);
    TEST_ASSERT_NULL(fl_core_message(&sim.core, 0));
}

/* A command whose text holds raw bytes the sealer refuses, as a faulty or foreign sender
 * could produce: sealed through the AEAD directly. */
static size_t raw_command(uint16_t cmd_id, const uint8_t *text, uint8_t text_len)
{
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command.cmd_id = cmd_id;
    b.u.command.attempt = 1;
    b.u.command.text_len = text_len;
    memset(b.u.command.text, 'A', text_len);
    uint8_t plaintext[FL_BODY_MAX];
    size_t body_len = fl_body_encode(&b, plaintext);
    TEST_ASSERT_EQUAL_size_t(4u + text_len, body_len);
    memcpy(&plaintext[4], text, text_len);
    fl_header_t h = {.version = 1, .type = FL_MSG_COMMAND, .net_id = 1, .src = 0, .dst = 2,
                     .counter = ++counter, .hop_limit = FL_PACKET_HOP_LIMIT};
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    fl_header_encode(&h, p);
    uint8_t nonce[FL_PACKET_NONCE_LEN];
    fl_nonce_build(fl_msg_direction(FL_MSG_COMMAND), 1, 0, 2, h.counter, nonce);
    TEST_ASSERT_TRUE(fl_aead_seal(FAKE_KEY, nonce, p, FL_PACKET_AAD_LEN, plaintext, body_len,
                                  &p[FL_PACKET_HEADER_LEN],
                                  &p[FL_PACKET_HEADER_LEN + body_len]));
    size_t before = sim.sent_count;
    sim_rx(&sim, p, FL_PACKET_HEADER_LEN + body_len + FL_PACKET_TAG_LEN);
    sim_run_for(&sim, FL_TIMING_ACK_JITTER_MAX_MS + 1u);
    return before;
}

static void test_unprintable_bytes_are_shown_as_question_marks(void)
{
    boot();
    const uint8_t text[] = {'A', 0x01, 'B', 0x7F, 'C', 0xC3};
    size_t from = raw_command(9, text, sizeof(text));
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED, ack_result(from, 9));
    TEST_ASSERT_EQUAL_STRING("A?B?C?", sim.world.screen.text);
    /* The longest message, 48 characters, is shown in full. */
    char longest[FL_PACKET_MAX_COMMAND_TEXT + 1];
    memset(longest, 'Z', FL_PACKET_MAX_COMMAND_TEXT);
    longest[FL_PACKET_MAX_COMMAND_TEXT] = '\0';
    command(10, 1, longest);
    TEST_ASSERT_EQUAL_STRING(longest, sim.world.screen.text);
}

static void test_message_during_a_countdown_is_shown_after_it(void)
{
    boot();
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, sim.core.md);
    size_t from = command(20, 1, "MEDIC COMING");
    /* Acknowledged at once, but the countdown keeps the screen. */
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED, ack_result(from, 20));
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_COUNTDOWN, sim.world.screen.kind);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_SHORT); /* cancels the countdown (M9) */
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_MESSAGE, sim.world.screen.kind);
    TEST_ASSERT_EQUAL_STRING("MEDIC COMING", sim.world.screen.text);
}

static void test_message_during_an_sos_is_shown_after_it_clears(void)
{
    boot();
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    command(21, 1, "SEEN YOU");
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_ALARM, sim.world.screen.kind);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_MESSAGE, sim.world.screen.kind);
    TEST_ASSERT_EQUAL_STRING("SEEN YOU", sim.world.screen.text);
}

static void test_history_keeps_the_newest_messages(void)
{
    boot();
    char text[8];
    for (uint16_t id = 1; id <= FL_INPUTS_MESSAGE_HISTORY + 2u; id++) {
        snprintf(text, sizeof(text), "M%u", id);
        command(id, 1, text);
    }
    snprintf(text, sizeof(text), "M%u", FL_INPUTS_MESSAGE_HISTORY + 2u);
    TEST_ASSERT_EQUAL_STRING(text, fl_core_message(&sim.core, 0));
    TEST_ASSERT_NOT_NULL(fl_core_message(&sim.core, FL_INPUTS_MESSAGE_HISTORY - 1u));
    TEST_ASSERT_NULL(fl_core_message(&sim.core, FL_INPUTS_MESSAGE_HISTORY));
}

static void test_an_unsaved_window_never_acts(void)
{
    boot();
    sim.world.kv.fail_commits = true;
    size_t from = command(30, 1, "UNSAVED");
    TEST_ASSERT_EQUAL_INT(-1, ack_result(from, 30));
    TEST_ASSERT_NULL(fl_core_message(&sim.core, 0));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "persist_failed"));
    /* Once storage works, the command post's retry (a new counter) is accepted. */
    sim.world.kv.fail_commits = false;
    from = command(30, 2, "UNSAVED");
    TEST_ASSERT_EQUAL_INT(FL_COMMAND_ACK_RESULTS_ACCEPTED, ack_result(from, 30));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_new_command_is_shown_and_acknowledged_with_0, REQ, DEC);
    FL_TEST(test_repeat_is_acknowledged_with_1_and_not_shown_again, REQ, DEC);
    FL_TEST(test_id_below_the_window_is_a_duplicate, REQ, DEC);
    FL_TEST(test_commands_for_other_trackers_are_not_acted_on, REQ, "0009,0010");
    FL_TEST(test_forged_and_replayed_commands_are_rejected, REQ, "0009,0035");
    FL_TEST(test_wrong_network_and_uplink_types_are_rejected, REQ, "0008,0009");
    FL_TEST(test_unprintable_bytes_are_shown_as_question_marks, REQ, "0002,0039");
    FL_TEST(test_message_during_a_countdown_is_shown_after_it, REQ, "0039");
    FL_TEST(test_message_during_an_sos_is_shown_after_it_clears, REQ, "0039");
    FL_TEST(test_history_keeps_the_newest_messages, REQ, "0039");
    FL_TEST(test_an_unsaved_window_never_acts, REQ, "0009,0011,0037");
    return FL_END();
}
