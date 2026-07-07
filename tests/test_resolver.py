from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from pathlib import Path

from goc_backtest.models import NormalizedTrade, TradingViewRow
from goc_backtest.resolver import (
    ResolutionError,
    SearchResponse,
    generate_symbol_candidates,
    resolve_option_contract,
    round_to_atm,
    strike_for_trade,
)


FIXTURES = Path("/Users/sajal/Documents/AlgoPine/tests/fixtures")


def fixture_payload(name: str) -> dict:
    with (FIXTURES / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


class ResolverTests(unittest.TestCase):
    def test_round_to_atm_for_all_indices(self) -> None:
        self.assertEqual(round_to_atm(25460, 50), 25450)
        self.assertEqual(round_to_atm(54264.7, 100), 54300)
        self.assertEqual(round_to_atm(81234, 100), 81200)

    def test_directional_strike_selection_matches_requested_rule(self) -> None:
        self.assertEqual(strike_for_trade(25460, 50, "CE"), 25500)
        self.assertEqual(strike_for_trade(25440, 50, "PE"), 25400)
        self.assertEqual(strike_for_trade(25450, 50, "CE"), 25450)
        self.assertEqual(strike_for_trade(25450, 50, "PE"), 25450)

    def test_generate_candidates_includes_weekly_and_monthly_patterns(self) -> None:
        candidates = generate_symbol_candidates("NIFTY", date(2026, 3, 20), 25500, "CE")
        self.assertIn("NIFTY2632425500CE", candidates)
        self.assertIn("NIFTY26MAR25500CE", candidates)

    def test_generate_sensex_candidates_include_weekly_and_monthly_patterns(self) -> None:
        candidates = generate_symbol_candidates("SENSEX", date(2026, 3, 20), 72800, "PE")
        self.assertIn("SENSEX2632472800PE", candidates)
        self.assertIn("SENSEX26MAR72800PE", candidates)

    def test_resolve_nifty_weekly_from_fixture(self) -> None:
        trade = build_trade("NIFTY", 25500.0, "LONG", datetime(2026, 3, 20, 11, 55))

        def fetch(query: str) -> SearchResponse:
            payload = fixture_payload("exact_search_nifty_weekly.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "NIFTY2632425500CE")
        self.assertEqual(contract.expiry, "2026-03-24")
        self.assertEqual(contract.option_type, "CE")

    def test_resolve_nifty_monthly_in_last_week_of_month(self) -> None:
        trade = build_trade("NIFTY", 24672.75, "SHORT", datetime(2025, 9, 29, 9, 20))

        def fetch(query: str) -> SearchResponse:
            symbol = query.removeprefix("NSE:")
            if symbol == "NIFTY25SEP24650PE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY25SEP24650PE",
                                "name": "NIFTY 2025 SEP 24650 PE",
                                "expiry": "2025-09-30",
                                "strike_price": 24650,
                                "option_type": "PUT",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            elif symbol == "NIFTY2593024650PE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY2593024650PE",
                                "name": "NIFTY 30 SEP WEEKLY 24650 PE",
                                "expiry": "2025-09-30",
                                "strike_price": 24650,
                                "option_type": "PUT",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "NIFTY25SEP24650PE")
        self.assertEqual(contract.expiry, "2025-09-30")

    def test_resolve_skips_same_day_expiry_for_overnight_trade(self) -> None:
        trade = build_trade("NIFTY", 24870.35, "LONG", datetime(2025, 9, 9, 15, 10), exit_time=datetime(2025, 9, 10, 9, 15))

        def fetch(query: str) -> SearchResponse:
            symbol = query.removeprefix("NSE:")
            if symbol == "NIFTY2590924900CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY2590924900CE",
                                "name": "NIFTY 09 SEP WEEKLY 24900 CE",
                                "expiry": "2025-09-09",
                                "strike_price": 24900,
                                "option_type": "CALL",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            elif symbol == "NIFTY2591624900CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY2591624900CE",
                                "name": "NIFTY 16 SEP WEEKLY 24900 CE",
                                "expiry": "2025-09-16",
                                "strike_price": 24900,
                                "option_type": "CALL",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "NIFTY2591624900CE")
        self.assertEqual(contract.expiry, "2025-09-16")

    def test_resolve_monthly_week_overnight_trade_uses_next_weekly_after_expiry(self) -> None:
        trade = build_trade("NIFTY", 25943.0, "LONG", datetime(2025, 10, 28, 15, 10), exit_time=datetime(2025, 10, 29, 9, 15))

        def fetch(query: str) -> SearchResponse:
            symbol = query.removeprefix("NSE:")
            if symbol == "NIFTY25OCT25950CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY25OCT25950CE",
                                "name": "NIFTY 2025 OCT 25950 CE",
                                "expiry": "2025-10-28",
                                "strike_price": 25950,
                                "option_type": "CALL",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            elif symbol == "NIFTY25N0425950CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY25N0425950CE",
                                "name": "NIFTY 04 NOV WEEKLY 25950 CE",
                                "expiry": "2025-11-04",
                                "strike_price": 25950,
                                "option_type": "CALL",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            elif symbol == "NIFTY25NOV25950CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "NSE",
                                "segment": "OPTIONS",
                                "symbol": "NIFTY25NOV25950CE",
                                "name": "NIFTY 2025 NOV 25950 CE",
                                "expiry": "2025-11-25",
                                "strike_price": 25950,
                                "option_type": "CALL",
                                "underlying_symbol": "NIFTY",
                                "contract_size": 65,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "NIFTY25N0425950CE")
        self.assertEqual(contract.expiry, "2025-11-04")

    def test_resolve_banknifty_monthly_only(self) -> None:
        trade = build_trade("BANKNIFTY", 54264.7, "LONG", datetime(2025, 9, 8, 11, 55))
        seen_queries: list[str] = []

        def fetch(query: str) -> SearchResponse:
            seen_queries.append(query)
            symbol = query.removeprefix("NSE:")
            if symbol == "BANKNIFTY25SEP54300CE":
                payload = fixture_payload("exact_search_banknifty_monthly.json")
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "BANKNIFTY25SEP54300CE")
        self.assertEqual(contract.expiry, "2025-09-30")
        self.assertEqual(seen_queries, ["NSE:BANKNIFTY25SEP54300CE"])

    def test_raise_when_no_symbol_matches(self) -> None:
        trade = build_trade("BANKNIFTY", 54264.7, "SHORT", datetime(2025, 9, 8, 11, 55))

        def fetch(query: str) -> SearchResponse:
            return SearchResponse(query=query, payload=fixture_payload("exact_search_miss.json"))

        with self.assertRaises(ResolutionError):
            resolve_option_contract(trade, fetch_search=fetch)

    def test_resolve_sensex_uses_bse_exchange(self) -> None:
        trade = build_trade("SENSEX", 80922.81, "LONG", datetime(2025, 9, 8, 9, 55))

        def fetch(query: str) -> SearchResponse:
            self.assertTrue(query.startswith("BSE:"))
            symbol = query.removeprefix("BSE:")
            if symbol == "SENSEX25SEP81000CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "BSE",
                                "segment": "OPTIONS",
                                "symbol": "SENSEX25SEP81000CE",
                                "name": "SENSEX 25 SEP 81000 CE",
                                "expiry": "2025-09-25",
                                "strike_price": 81000,
                                "option_type": "CALL",
                                "underlying_symbol": "SENSEX",
                                "contract_size": 10,
                                "tick_size": 0.05,
                            }
                        ]
                    }
                }
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.exchange, "BSE")
        self.assertEqual(contract.symbol, "SENSEX25SEP81000CE")


def build_trade(
    underlying: str,
    entry_price: float,
    direction: str,
    entry_time: datetime,
    exit_time: datetime | None = None,
) -> NormalizedTrade:
    option_side = "CE" if direction == "LONG" else "PE"
    row = TradingViewRow(
        trade_no=1,
        type="Entry long" if direction == "LONG" else "Entry short",
        timestamp=entry_time,
        signal=direction.title(),
        price_inr=entry_price,
        position_size_qty=15,
        position_size_value=entry_price * 15,
        net_pnl_inr=0.0,
        net_pnl_pct=0.0,
        favorable_excursion_inr=0.0,
        favorable_excursion_pct=0.0,
        adverse_excursion_inr=0.0,
        adverse_excursion_pct=0.0,
        cumulative_pnl_inr=0.0,
        cumulative_pnl_pct=0.0,
        raw={},
    )
    exit_row = TradingViewRow(
        trade_no=1,
        type="Exit long" if direction == "LONG" else "Exit short",
        timestamp=exit_time or entry_time,
        signal=f"{direction.title()} Exit",
        price_inr=entry_price,
        position_size_qty=15,
        position_size_value=entry_price * 15,
        net_pnl_inr=0.0,
        net_pnl_pct=0.0,
        favorable_excursion_inr=0.0,
        favorable_excursion_pct=0.0,
        adverse_excursion_inr=0.0,
        adverse_excursion_pct=0.0,
        cumulative_pnl_inr=0.0,
        cumulative_pnl_pct=0.0,
        raw={},
    )
    return NormalizedTrade(
        trade_no=1,
        underlying=underlying,
        direction=direction,
        option_side=option_side,
        entry_time=entry_time,
        exit_time=exit_time or entry_time,
        entry_spot_price=entry_price,
        exit_spot_price=entry_price,
        quantity=15,
        entry_row=row,
        exit_row=exit_row,
    )


if __name__ == "__main__":
    unittest.main()
