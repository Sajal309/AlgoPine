import { ChangeEvent, useEffect, useRef, useState } from "react";
import { api, ChartDataset, WatchlistRecord } from "../lib/api";

interface Props {
  selectedId?: string | null;
  onSelect: (datasetId: string | null) => void;
  onListChange?: (datasets: ChartDataset[]) => void;
}

type YahooInterval = "1m" | "5m" | "15m" | "30m" | "1h" | "1d";
type DhanInterval = "1" | "5" | "15" | "25" | "60" | "1d";

const YAHOO_PERIODS = ["max", "10y", "5y", "2y", "1y", "6mo", "3mo", "1mo", "5d"];
const YAHOO_INTERVALS: YahooInterval[] = ["1d", "1h", "30m", "15m", "5m", "1m"];
const DHAN_INTERVALS: DhanInterval[] = ["1d", "60", "25", "15", "5", "1"];

export function DatasetUploader({ selectedId, onSelect, onListChange }: Props) {
  const [datasets, setDatasets] = useState<ChartDataset[]>([]);
  const [uploading, setUploading] = useState(false);
  const [importingYahoo, setImportingYahoo] = useState(false);
  const [downloadingYahoo, setDownloadingYahoo] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [yahooSymbol, setYahooSymbol] = useState("RELIANCE.NS");
  const [yahooPeriod, setYahooPeriod] = useState("max");
  const [yahooInterval, setYahooInterval] = useState<YahooInterval>("1d");
  const [importingDhan, setImportingDhan] = useState(false);
  const [downloadingDhan, setDownloadingDhan] = useState(false);
  const [downloadingDhanWatchlist, setDownloadingDhanWatchlist] = useState(false);
  const [dhanSecurityId, setDhanSecurityId] = useState("RELIANCE");
  const [dhanExchangeSegment, setDhanExchangeSegment] = useState("NSE_EQ");
  const [dhanInstrument, setDhanInstrument] = useState("EQUITY");
  const [dhanInterval, setDhanInterval] = useState<DhanInterval>("1d");
  const [dhanFromDate, setDhanFromDate] = useState("2020-01-01");
  const [dhanToDate, setDhanToDate] = useState(new Date().toISOString().slice(0, 10));
  const [dhanExpiryDate, setDhanExpiryDate] = useState("");
  const [dhanStrikePrices, setDhanStrikePrices] = useState("");
  const [dhanOptionType, setDhanOptionType] = useState("Both");
  const [watchlists, setWatchlists] = useState<WatchlistRecord[]>([]);
  const [watchlistId, setWatchlistId] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const selectedDataset = datasets.find((dataset) => dataset.id === selectedId) ?? null;

  const load = async () => {
    try {
      const [list, watchlistItems] = await Promise.all([api.listDatasets(), api.listWatchlists()]);
      setDatasets(list);
      setWatchlists(watchlistItems);
      setWatchlistId((current) => current || watchlistItems[0]?.id || "");
      onListChange?.(list);
    } catch {
      // silent
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    setUploading(true);
    setError(null);
    try {
      const dataset = await api.uploadDataset(file);
      await load();
      onSelect(dataset.id);
    } catch (err) {
      setError((err as Error).message || "Upload failed");
    } finally {
      setUploading(false);
      if (fileRef.current) {
        fileRef.current.value = "";
      }
    }
  };

  const importYahoo = async () => {
    if (!yahooSymbol.trim()) {
      setError("Yahoo symbol is required.");
      return;
    }
    setImportingYahoo(true);
    setError(null);
    try {
      const dataset = await api.importYahooDataset({
        symbol: yahooSymbol.trim(),
        period: yahooPeriod,
        interval: yahooInterval,
      });
      await load();
      onSelect(dataset.id);
    } catch (err) {
      setError((err as Error).message || "Yahoo import failed");
    } finally {
      setImportingYahoo(false);
    }
  };

  const downloadYahoo = async () => {
    const symbol = yahooSymbol.trim();
    if (!symbol) {
      setError("Yahoo symbol is required.");
      return;
    }
    setDownloadingYahoo(true);
    setError(null);
    try {
      const blob = await api.downloadYahooDatasetCsv({
        symbol,
        period: yahooPeriod,
        interval: yahooInterval,
      });
      const safeSymbol = symbol.toUpperCase().replace(/[^A-Z0-9._-]/g, "-") || "SYMBOL";
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `yahoo-ohlcv-${safeSymbol}-${yahooPeriod}-${yahooInterval}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError((err as Error).message || "Yahoo download failed");
    } finally {
      setDownloadingYahoo(false);
    }
  };

  const importDhan = async () => {
    if (!dhanSecurityId.trim()) {
      setError("Dhan NSE symbol or security ID is required.");
      return;
    }
    setImportingDhan(true);
    setError(null);
    try {
      const dataset = await api.importDhanDataset({
        security_id: dhanSecurityId.trim(),
        exchange_segment: dhanExchangeSegment,
        instrument: dhanInstrument,
        interval: dhanInterval,
        from_date: dhanFromDate,
        to_date: dhanToDate,
        use_saved_credentials: true,
      });
      await load();
      onSelect(dataset.id);
    } catch (err) {
      setError((err as Error).message || "Dhan import failed");
    } finally {
      setImportingDhan(false);
    }
  };

  const downloadDhan = async () => {
    const symbol = dhanSecurityId.trim();
    if (!symbol) {
      setError("Dhan NSE symbol or security ID is required.");
      return;
    }
    setDownloadingDhan(true);
    setError(null);
    try {
      const isOptions = dhanInstrument === "OPTIDX" || dhanInstrument === "OPTSTK";
      const hasOptionParams = dhanExpiryDate || dhanStrikePrices;
      const isZip = isOptions && hasOptionParams;

      const blob = await api.downloadDhanDatasetCsv({
        security_id: symbol,
        exchange_segment: dhanExchangeSegment,
        instrument: dhanInstrument,
        interval: dhanInterval,
        from_date: dhanFromDate,
        to_date: dhanToDate,
        expiry_date: isOptions && dhanExpiryDate ? dhanExpiryDate : undefined,
        strike_prices: isOptions && dhanStrikePrices ? dhanStrikePrices : undefined,
        option_type: isOptions ? dhanOptionType : undefined,
      });
      const safeSymbol = symbol.toUpperCase().replace(/[^A-Z0-9._-]/g, "-") || "SYMBOL";
      const safeInterval = dhanInterval === "60" ? "1h" : dhanInterval === "1d" ? "1d" : `${dhanInterval}m`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      const extension = isZip ? "zip" : "csv";
      const filenamePrefix = isZip ? "dhan-options" : "dhan-ohlcv";
      const expiryStr = isZip && dhanExpiryDate ? `-exp-${dhanExpiryDate}` : "";
      anchor.download = `${filenamePrefix}-${safeSymbol}${expiryStr}-${safeInterval}.${extension}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError((err as Error).message || "Dhan download failed");
    } finally {
      setDownloadingDhan(false);
    }
  };

  const downloadDhanWatchlist = async () => {
    const selectedWatchlist = watchlists.find((item) => item.id === watchlistId) ?? null;
    if (!selectedWatchlist) {
      setError("Select a watchlist first.");
      return;
    }
    setDownloadingDhanWatchlist(true);
    setError(null);
    try {
      const blob = await api.downloadDhanWatchlistZip(selectedWatchlist.id, {
        exchange_segment: dhanExchangeSegment,
        instrument: dhanInstrument,
        interval: dhanInterval,
        from_date: dhanFromDate,
        to_date: dhanToDate,
      });
      const safeName = selectedWatchlist.name.toUpperCase().replace(/[^A-Z0-9._-]/g, "-") || "WATCHLIST";
      const safeInterval = dhanInterval === "60" ? "1h" : dhanInterval === "1d" ? "1d" : `${dhanInterval}m`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `dhan-watchlist-ohlcv-${safeName}-${safeInterval}-${dhanFromDate}-to-${dhanToDate}.zip`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError((err as Error).message || "Dhan watchlist download failed");
    } finally {
      setDownloadingDhanWatchlist(false);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.deleteDataset(id);
      if (selectedId === id) {
        onSelect(null);
      }
      await load();
    } catch (err) {
      setError((err as Error).message || "Delete failed");
    }
  };

  return (
    <div className="dataset-console">
      <div className="dataset-source-grid">
        <section className="dataset-source-card">
          <div className="dataset-source-head">
            <strong>Yahoo Finance</strong>
            <span>No API key</span>
          </div>
          <label>
            <span>Symbol</span>
            <input value={yahooSymbol} placeholder="RELIANCE.NS, AAPL, NIFTYBEES.NS" onChange={(event) => setYahooSymbol(event.target.value)} />
          </label>
          <div className="compact-grid">
            <label>
              <span>Period</span>
              <select value={yahooPeriod} onChange={(event) => setYahooPeriod(event.target.value)}>
                {YAHOO_PERIODS.map((period) => <option key={period} value={period}>{period}</option>)}
              </select>
            </label>
            <label>
              <span>Interval</span>
              <select value={yahooInterval} onChange={(event) => setYahooInterval(event.target.value as YahooInterval)}>
                {YAHOO_INTERVALS.map((interval) => <option key={interval} value={interval}>{interval}</option>)}
              </select>
            </label>
          </div>
          <div className="dataset-action-row">
            <button type="button" className="dataset-primary-action" onClick={() => void importYahoo()} disabled={importingYahoo || downloadingYahoo}>
              {importingYahoo ? "Importing..." : "Import Yahoo data"}
            </button>
            <button type="button" className="dataset-secondary-action" onClick={() => void downloadYahoo()} disabled={importingYahoo || downloadingYahoo}>
              {downloadingYahoo ? "Downloading..." : "Download OHLCV CSV"}
            </button>
          </div>
        </section>

        <section className="dataset-source-card">
          <div className="dataset-source-head">
            <strong>Dhan Data API</strong>
            <span>Saved token</span>
          </div>
          <label>
            <span>NSE symbol / Dhan ID</span>
            <input value={dhanSecurityId} placeholder="RELIANCE, ABB, NIFTY, or 2885" onChange={(event) => setDhanSecurityId(event.target.value)} />
          </label>
          <div className="compact-grid">
            <label>
              <span>Exchange</span>
              <select value={dhanExchangeSegment} onChange={(event) => setDhanExchangeSegment(event.target.value)}>
                <option value="NSE_EQ">NSE equity</option>
                <option value="NSE_FNO">NSE F&O</option>
                <option value="IDX_I">Index</option>
                <option value="BSE_EQ">BSE equity</option>
                <option value="MCX_COMM">MCX commodity</option>
              </select>
            </label>
            <label>
              <span>Instrument</span>
              <select value={dhanInstrument} onChange={(event) => setDhanInstrument(event.target.value)}>
                <option value="EQUITY">Equity</option>
                <option value="INDEX">Index</option>
                <option value="FUTSTK">Stock future</option>
                <option value="FUTIDX">Index future</option>
                <option value="OPTSTK">Stock option</option>
                <option value="OPTIDX">Index option</option>
              </select>
            </label>
          </div>
          {(dhanInstrument === "OPTIDX" || dhanInstrument === "OPTSTK") && (
            <>
              <div className="compact-grid">
                <label>
                  <span>Expiry Date</span>
                  <input type="date" value={dhanExpiryDate} onChange={(event) => setDhanExpiryDate(event.target.value)} />
                </label>
                <label>
                  <span>Option Type</span>
                  <select value={dhanOptionType} onChange={(event) => setDhanOptionType(event.target.value)}>
                    <option value="Both">Both (CE & PE)</option>
                    <option value="CE">Call (CE)</option>
                    <option value="PE">Put (PE)</option>
                  </select>
                </label>
              </div>
              <label>
                <span>Strike Prices (comma-separated)</span>
                <input value={dhanStrikePrices} placeholder="e.g. 22000, 22100, 22200" onChange={(event) => setDhanStrikePrices(event.target.value)} />
              </label>
            </>
          )}
          <div className="compact-grid">
            <label>
              <span>From</span>
              <input type="date" value={dhanFromDate} onChange={(event) => setDhanFromDate(event.target.value)} />
            </label>
            <label>
              <span>To</span>
              <input type="date" value={dhanToDate} onChange={(event) => setDhanToDate(event.target.value)} />
            </label>
          </div>
          <label>
            <span>Interval</span>
            <select value={dhanInterval} onChange={(event) => setDhanInterval(event.target.value as DhanInterval)}>
              {DHAN_INTERVALS.map((interval) => <option key={interval} value={interval}>{interval === "60" ? "1h" : interval === "1d" ? "1d" : `${interval}m`}</option>)}
            </select>
          </label>
          <div className="dataset-action-row">
            <button type="button" className="dataset-primary-action" onClick={() => void importDhan()} disabled={importingDhan || downloadingDhan}>
              {importingDhan ? "Importing..." : "Import Dhan data"}
            </button>
            <button type="button" className="dataset-secondary-action" onClick={() => void downloadDhan()} disabled={importingDhan || downloadingDhan}>
              {downloadingDhan ? "Downloading..." : "Download OHLCV CSV"}
            </button>
          </div>
          <div className="dataset-watchlist-download">
            <label>
              <span>Watchlist batch</span>
              <select value={watchlistId} onChange={(event) => setWatchlistId(event.target.value)} disabled={watchlists.length === 0}>
                {watchlists.length === 0 ? (
                  <option value="">No watchlists saved</option>
                ) : (
                  watchlists.map((watchlist) => (
                    <option key={watchlist.id} value={watchlist.id}>
                      {watchlist.name} ({watchlist.symbols.length})
                    </option>
                  ))
                )}
              </select>
            </label>
            <button type="button" className="dataset-secondary-action" onClick={() => void downloadDhanWatchlist()} disabled={!watchlistId || downloadingDhanWatchlist}>
              {downloadingDhanWatchlist ? "Downloading ZIP..." : "Download watchlist ZIP"}
            </button>
          </div>
        </section>

        <section className="dataset-source-card">
          <div className="dataset-source-head">
            <strong>CSV Import</strong>
            <span>TradingView export</span>
          </div>
          <label className="dataset-file-drop">
            <span>{uploading ? "Uploading..." : "Choose CSV file"}</span>
            <input ref={fileRef} type="file" accept=".csv" onChange={(event) => void handleFileChange(event)} disabled={uploading} />
          </label>
        </section>
      </div>

      {datasets.length > 0 ? (
        <div className="dataset-list">
          <div className="dataset-source-head">
            <strong>Selected For Strategy Lab</strong>
            <span>{selectedDataset ? `${selectedDataset.bar_count} bars` : `${datasets.length} available`}</span>
          </div>
          {selectedDataset ? (
            <div className="dataset-selected-card">
              <strong>{selectedDataset.name}</strong>
              <span>{selectedDataset.symbol_hint || "Manual"} · {selectedDataset.timeframe} · used only when Data source is manual dataset</span>
            </div>
          ) : null}
          <select value={selectedId || ""} onChange={(event) => onSelect(event.target.value || null)}>
            <option value="">Choose chart data for backtest</option>
            {datasets.map((dataset) => (
              <option key={dataset.id} value={dataset.id}>
                {dataset.name} ({dataset.bar_count} bars, {dataset.timeframe})
              </option>
            ))}
          </select>
          {selectedId ? (
            <button type="button" className="dataset-danger-action" onClick={() => void handleDelete(selectedId)}>
              Delete selected dataset
            </button>
          ) : null}
        </div>
      ) : (
        <div className="muted-text">Yahoo Finance runs directly by default. Save Yahoo data or upload CSV only when you want a manual dataset override.</div>
      )}

      {error ? <div className="dataset-error">{error}</div> : null}
    </div>
  );
}
