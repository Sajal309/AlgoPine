#!/usr/bin/env python3
from __future__ import annotations

import json
import uuid
from pathlib import Path


TV_SUPPORT = Path("/Users/sajal/Library/Application Support/TradingView")
USER_STORAGE = TV_SUPPORT / "TVUserStorage"
DEFAULT_SYMBOL = "NSE:NIFTY"
DEFAULT_URL = "https://www.tradingview.com/chart/jMU6s1Cy/"


def build_chart_window() -> dict:
    window_id = str(uuid.uuid4())
    tab_id = str(uuid.uuid4())
    return {
        "persistentId": window_id,
        "options": {
            "windowOptions": {
                "width": 1600,
                "height": 1000,
                "minWidth": 500,
                "minHeight": 350,
                "show": True,
                "x": 40,
                "y": 40,
                "state": 4,
            },
            "titleBarOptions": {
                "showMainMenu": True,
                "showTabs": True,
                "showMaximize": True,
                "showMinimize": True,
            },
        },
        "tabs": [
            {
                "persistentId": tab_id,
                "active": True,
                "pinned": False,
                "title": "NIFTY",
                "url": DEFAULT_URL,
                "fullscreen": False,
                "symbol": {
                    "layoutType": "s",
                    "charts": [
                        {
                            "active": True,
                            "interval": "5",
                            "symbol": DEFAULT_SYMBOL,
                        }
                    ],
                },
            }
        ],
    }


def repair_settings_file(path: Path) -> bool:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return False

    app = data.setdefault("app", {})
    windows = app.get("chartWindows")
    if isinstance(windows, list) and _has_chart_tab(windows):
        return False

    backup = path.with_suffix(path.suffix + ".algopine-bak")
    if not backup.exists():
        backup.write_text(json.dumps(data, indent=2))

    chart_window = build_chart_window()
    app["chartWindows"] = [chart_window]
    app["state"] = {"focusedWindowId": chart_window["persistentId"]}
    path.write_text(json.dumps(data, indent=2))
    return True


def main() -> int:
    repaired: list[str] = []
    app_state_path = TV_SUPPORT / "TVAppStorage" / "appState.json"
    if app_state_path.exists():
        try:
            app_state = json.loads(app_state_path.read_text())
        except json.JSONDecodeError:
            app_state = {}
        backup = app_state_path.with_suffix(app_state_path.suffix + ".algopine-bak")
        if not backup.exists():
            backup.write_text(json.dumps(app_state, indent=2))
        app_state["disableHardwareAcceleration"] = True
        app_state["forcedMacOsEnableHardwareAcceleration"] = False
        app_state_path.write_text(json.dumps(app_state, indent=2))

    if USER_STORAGE.exists():
        for path in USER_STORAGE.glob("*/settings.json"):
            if repair_settings_file(path):
                repaired.append(str(path))
    print(json.dumps({"repaired": repaired}, indent=2))
    return 0


def _has_chart_tab(windows: list) -> bool:
    for window in windows:
        if not isinstance(window, dict):
            continue
        for tab in window.get("tabs") or []:
            if not isinstance(tab, dict):
                continue
            url = str(tab.get("url") or "")
            if "tradingview.com/chart/" in url:
                return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())
