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

    def test_generate_candidates_includes_weekly_and_monthly_patterns(self) -> None:
        candidates = generate_symbol_candidates("NIFTY", date(2026, 3, 20), 25500, "CE")
        self.assertIn("NIFTY2632425500CE", candidates)
        self.assertIn("NIFTY26MAR25500CE", candidates)

    def test_resolve_nifty_weekly_from_fixture(self) -> None:
        trade = build_trade("NIFTY", 25500.0, "LONG", datetime(2026, 3, 20, 11, 55))

        def fetch(query: str) -> SearchResponse:
            payload = fixture_payload("exact_search_nifty_weekly.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "NIFTY2632425500CE")
        self.assertEqual(contract.expiry, "2026-03-24")
        self.assertEqual(contract.option_type, "CE")

    def test_resolve_banknifty_monthly_after_weekly_miss(self) -> None:
        trade = build_trade("BANKNIFTY", 54264.7, "LONG", datetime(2025, 9, 8, 11, 55))

        def fetch(query: str) -> SearchResponse:
            symbol = query.removeprefix("NSE:")
            if symbol == "BANKNIFTY25SEP54300CE":
                payload = fixture_payload("exact_search_banknifty_monthly.json")
            else:
                payload = fixture_payload("exact_search_miss.json")
            return SearchResponse(query=query, payload=payload)

        contract = resolve_option_contract(trade, fetch_search=fetch)
        self.assertEqual(contract.symbol, "BANKNIFTY25SEP54300CE")
        self.assertEqual(contract.expiry, "2025-09-30")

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
            if symbol == "SENSEX25SEP80900CE":
                payload = {
                    "payload": {
                        "results": [
                            {
                                "exchange": "BSE",
                                "segment": "OPTIONS",
                                "symbol": "SENSEX25SEP80900CE",
                                "name": "SENSEX 25 SEP 80900 CE",
                                "expiry": "2025-09-25",
                                "strike_price": 80900,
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
        self.assertEqual(contract.symbol, "SENSEX25SEP80900CE")


def build_trade(underlying: str, entry_price: float, direction: str, entry_time: datetime) -> NormalizedTrade:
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
        timestamp=entry_time,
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
        exit_time=entry_time,
        entry_spot_price=entry_price,
        exit_spot_price=entry_price,
        quantity=15,
        entry_row=row,
        exit_row=exit_row,
    )


if __name__ == "__main__":
    unittest.main()
