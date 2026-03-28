from __future__ import annotations

import struct
import unittest

from alp.dhan_market_data import parse_feed_packet


class MarketDataParsingTests(unittest.TestCase):
    def test_parse_ticker_packet(self) -> None:
        packet = bytearray(16)
        packet[0] = 2
        packet[3] = 1
        struct.pack_into("<i", packet, 4, 13)
        struct.pack_into("<f", packet, 8, 54321.5)
        struct.pack_into("<i", packet, 12, 1711603800)
        parsed = parse_feed_packet(bytes(packet))
        self.assertEqual(parsed.response_code, 2)
        self.assertEqual(parsed.security_id, "13")
        self.assertAlmostEqual(parsed.payload["ltp"], 54321.5, places=3)


if __name__ == "__main__":
    unittest.main()
