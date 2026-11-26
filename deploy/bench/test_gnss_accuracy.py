import unittest

from gnss_accuracy import coordinate, decode_active_rmc, distance_m, summarize_sample


EXAMPLE = "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"


class StationaryGnssTest(unittest.TestCase):
    def test_published_fix_and_speed(self):
        lat, lon, speed = decode_active_rmc(EXAMPLE)
        self.assertAlmostEqual(lat, 48.1173)
        self.assertAlmostEqual(lon, 11.5166666667)
        self.assertAlmostEqual(speed, 11.5235555556)

    def test_south_and_west(self):
        self.assertAlmostEqual(coordinate("3351.000", "S", True), -33.85)
        self.assertAlmostEqual(coordinate("12230.000", "W", False), -122.5)

    def test_boundary_coordinates(self):
        self.assertEqual(coordinate("9000.000", "N", True), 90)
        self.assertEqual(coordinate("18000.000", "W", False), -180)
        for value, hemisphere, latitude in [("9000.01", "N", True), ("18001", "E", False),
                                            ("1260", "S", True), ("12", "N", True),
                                            ("00000", "N", False)]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                coordinate(value, hemisphere, latitude)

    def test_rejects_corruption_and_void_status(self):
        for sentence in (EXAMPLE[:-1], EXAMPLE[:-2] + "00", "$GNRMC,,V,,,,,,,,,,N,V*37"):
            with self.subTest(sentence=sentence), self.assertRaises(ValueError):
                decode_active_rmc(sentence)

    def test_speed_can_be_unavailable(self):
        self.assertIsNone(decode_active_rmc(EXAMPLE.replace("022.4", "").split("*")[0]
                                            + "*40")[2])

    def test_phone_comparison(self):
        reply = "gnss-fix bytes=200 active=2 void=3 first_ms=4231 last_ms=58742 " + EXAMPLE
        self.assertIn("within 10 m", summarize_sample(reply, (48.1173, 11.5166667)))
        with self.assertRaisesRegex(ValueError, "outside 10 m"):
            summarize_sample(reply, (48.1183, 11.5166667))
        self.assertAlmostEqual(distance_m(0, 179.999, 0, -179.999), 222.39, places=2)

    def test_fix_lost_preserves_time_but_clears_position(self):
        reply = "gnss-fix bytes=12345 active=3 void=57 first_ms=1500 last_ms=59800"
        summary = summarize_sample(reply, None)
        self.assertIn("First active RMC at 1.500 s", summary)
        self.assertIn("no fix", summary)
        self.assertNotIn("Phone separation", summary)
        self.assertNotIn("Speed", summary)
        with self.assertRaisesRegex(ValueError, "Phone comparison unavailable"):
            summarize_sample(reply, (0, 0))

    def test_no_fix_and_no_data_are_distinct(self):
        self.assertIn("no fix", summarize_sample(
            "gnss-fix bytes=45000 active=0 void=59 first_ms=-1 last_ms=59200", None))
        with self.assertRaises(ValueError):
            summarize_sample("gnss-fix bytes=0 active=0 void=0 first_ms=-1 last_ms=-1", None)


if __name__ == "__main__":
    unittest.main()
