import unittest

from autonomy.wifi_announcer import WiFiAnnouncer, classify_network


class TestWiFiAnnouncer(unittest.TestCase):
    def test_classify_wifi_vs_hotspot(self):
        self.assertEqual(classify_network("ELMWOODMESH"), "wifi")
        self.assertEqual(classify_network("HomeWiFi_5G"), "wifi")
        self.assertEqual(classify_network("JamesV5"), "hotspot")
        self.assertEqual(classify_network("James's iPhone"), "hotspot")
        self.assertEqual(classify_network(""), "")

    def test_announces_on_connect_and_switch_only(self):
        spoken = []
        ssids = iter(["", "ELMWOODMESH", "ELMWOODMESH", "", "JamesV5", "JamesV5"])
        ann = WiFiAnnouncer(speak_fn=spoken.append, ssid_reader=lambda: next(ssids))

        self.assertIsNone(ann.check_once())
        self.assertEqual(ann.check_once(), "Wi-Fi connected!")
        self.assertIsNone(ann.check_once())  # same SSID -> no repeat
        self.assertIsNone(ann.check_once())  # disconnected
        self.assertEqual(ann.check_once(), "Hotspot connected!")
        self.assertIsNone(ann.check_once())  # same hotspot -> no repeat
        self.assertEqual(spoken, ["Wi-Fi connected!", "Hotspot connected!"])


if __name__ == "__main__":
    unittest.main()
