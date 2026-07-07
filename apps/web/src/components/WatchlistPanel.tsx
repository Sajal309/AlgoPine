import { useCallback, useEffect, useRef, useState } from "react";
import { api, WatchlistRecord, WatchlistQuote } from "../lib/api";

interface WatchlistPanelProps {
  open: boolean;
  onToggle: () => void;
  onSymbolClick?: (symbol: string) => void;
  rankings?: Record<string, number>;
}

const numberFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

function formatPrice(value: number | null): string {
  if (value === null || value === undefined) return "—";
  return numberFmt.format(value);
}

function formatChange(value: number | null): string {
  if (value === null || value === undefined) return "—";
  return `${value > 0 ? "+" : ""}${numberFmt.format(value)}`;
}

function formatChangePct(value: number | null): string {
  if (value === null || value === undefined) return "—";
  return `${value > 0 ? "+" : ""}${numberFmt.format(value)}%`;
}

function cleanDisplaySymbol(symbol: string, rankings?: Record<string, number>): string {
  const cleanBase = symbol.replace(/\.(NS|BO)$/i, "");
  const cleanKey = symbol.replace(/^(NSE|BSE):/i, "").replace(/\.(NS|BO)$/i, "").trim().toUpperCase();
  if (rankings && rankings[cleanKey]) {
    return `${cleanBase} (#${rankings[cleanKey]})`;
  }
  return cleanBase;
}

export function WatchlistPanel({ open, onToggle, onSymbolClick, rankings }: WatchlistPanelProps) {
  const [watchlists, setWatchlists] = useState<WatchlistRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [quotes, setQuotes] = useState<WatchlistQuote[]>([]);
  const [loading, setLoading] = useState(false);
  const [quotesLoading, setQuotesLoading] = useState(false);
  const [error, setError] = useState("");
  const [showMenu, setShowMenu] = useState(false);
  const [showAddSymbol, setShowAddSymbol] = useState(false);
  const [newSymbolValue, setNewSymbolValue] = useState("");
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [newWatchlistName, setNewWatchlistName] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const selected = watchlists.find((w) => w.id === selectedId) ?? null;

  const refreshWatchlists = useCallback(async () => {
    try {
      setLoading(true);
      const items = await api.listWatchlists();
      setWatchlists(items);
      if (items.length > 0 && !items.find((w) => w.id === selectedId)) {
        setSelectedId(items[0].id);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [selectedId]);

  const fetchQuotes = useCallback(async (watchlistId: string) => {
    if (!watchlistId) return;
    try {
      setQuotesLoading(true);
      const items = await api.getWatchlistQuotes(watchlistId);
      setQuotes(items);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setQuotesLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void refreshWatchlists();
    }
  }, [open, refreshWatchlists]);

  useEffect(() => {
    if (open && selectedId) {
      void fetchQuotes(selectedId);
    }
  }, [open, selectedId, fetchQuotes]);

  // Close menu on outside click
  useEffect(() => {
    if (!showMenu) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setShowMenu(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [showMenu]);

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      setLoading(true);
      const created = await api.importWatchlist(file);
      await refreshWatchlists();
      setSelectedId(created.id);
      setShowMenu(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleCreate = async () => {
    const name = newWatchlistName.trim();
    if (!name) return;
    try {
      const created = await api.createWatchlist({ name, symbols: [] });
      await refreshWatchlists();
      setSelectedId(created.id);
      setShowCreateDialog(false);
      setNewWatchlistName("");
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleDelete = async () => {
    if (!selectedId) return;
    try {
      await api.deleteWatchlist(selectedId);
      const remaining = watchlists.filter((w) => w.id !== selectedId);
      setWatchlists(remaining);
      setSelectedId(remaining[0]?.id ?? "");
      setQuotes([]);
      setShowMenu(false);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleAddSymbol = async () => {
    const sym = newSymbolValue.trim().toUpperCase();
    if (!sym || !selected) return;
    const formatted = sym.includes(".") || sym.startsWith("^") ? sym : `${sym}.NS`;
    if (selected.symbols.includes(formatted)) {
      setNewSymbolValue("");
      setShowAddSymbol(false);
      return;
    }
    try {
      const updated = await api.updateWatchlist(selectedId, {
        symbols: [...selected.symbols, formatted],
      });
      setWatchlists((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
      setNewSymbolValue("");
      setShowAddSymbol(false);
      void fetchQuotes(selectedId);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleRemoveSymbol = async (sym: string) => {
    if (!selected) return;
    try {
      const updated = await api.updateWatchlist(selectedId, {
        symbols: selected.symbols.filter((s) => s !== sym),
      });
      setWatchlists((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
      setQuotes((prev) => prev.filter((q) => q.symbol !== sym));
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <>
      {/* Collapsed tab */}
      {!open && (
        <button
          type="button"
          className="watchlist-collapse-tab"
          onClick={onToggle}
          title="Open watchlist"
        >
          <span>Watchlist</span>
        </button>
      )}

      {/* Panel */}
      <aside className={`watchlist-panel ${open ? "open" : "closed"}`}>
        {/* Header */}
        <div className="wl-header">
          <div className="wl-header-left">
            <button type="button" className="wl-collapse-btn" onClick={onToggle} title="Collapse watchlist">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M15 6l-6 6 6 6" />
              </svg>
            </button>
            <select
              className="wl-selector"
              value={selectedId}
              onChange={(e) => {
                setSelectedId(e.target.value);
                setQuotes([]);
              }}
            >
              {watchlists.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
              {watchlists.length === 0 && <option value="">No watchlists</option>}
            </select>
          </div>
          <div className="wl-header-actions">
            <button
              type="button"
              className="wl-icon-btn"
              onClick={() => setShowAddSymbol(!showAddSymbol)}
              title="Add symbol"
            >
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M12 5v14" />
                <path d="M5 12h14" />
              </svg>
            </button>
            <button
              type="button"
              className="wl-icon-btn"
              onClick={() => selectedId && fetchQuotes(selectedId)}
              disabled={quotesLoading}
              title="Refresh quotes"
            >
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 12a8 8 0 1 0 2.3-5.7" />
                <path d="M4 4v5h5" />
              </svg>
            </button>
            <div className="wl-menu-anchor" ref={menuRef}>
              <button
                type="button"
                className="wl-icon-btn"
                onClick={() => setShowMenu(!showMenu)}
                title="More options"
              >
                <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor">
                  <circle cx="5" cy="12" r="2" />
                  <circle cx="12" cy="12" r="2" />
                  <circle cx="19" cy="12" r="2" />
                </svg>
              </button>
              {showMenu && (
                <div className="wl-dropdown">
                  <button type="button" onClick={() => { setShowCreateDialog(true); setShowMenu(false); }}>
                    New watchlist
                  </button>
                  <button type="button" onClick={() => { fileInputRef.current?.click(); setShowMenu(false); }}>
                    Import .txt
                  </button>
                  {selected && (
                    <button type="button" className="wl-danger" onClick={handleDelete}>
                      Delete "{selected.name}"
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Add symbol row */}
        {showAddSymbol && (
          <div className="wl-add-row">
            <input
              type="text"
              placeholder="e.g. RELIANCE"
              value={newSymbolValue}
              onChange={(e) => setNewSymbolValue(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void handleAddSymbol(); if (e.key === "Escape") setShowAddSymbol(false); }}
              autoFocus
            />
            <button type="button" onClick={() => void handleAddSymbol()}>Add</button>
          </div>
        )}

        {/* Create dialog */}
        {showCreateDialog && (
          <div className="wl-add-row">
            <input
              type="text"
              placeholder="Watchlist name"
              value={newWatchlistName}
              onChange={(e) => setNewWatchlistName(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void handleCreate(); if (e.key === "Escape") setShowCreateDialog(false); }}
              autoFocus
            />
            <button type="button" onClick={() => void handleCreate()}>Create</button>
          </div>
        )}

        {/* Column header */}
        <div className="wl-col-header">
          <span className="wl-col-sym">Symbol</span>
          <span className="wl-col-num">Last</span>
          <span className="wl-col-num">Chg</span>
          <span className="wl-col-num">Chg%</span>
        </div>

        {/* Symbol rows */}
        <div className="wl-body">
          {quotesLoading && quotes.length === 0 && (
            <div className="wl-empty">Loading quotes...</div>
          )}
          {!quotesLoading && selected && selected.symbols.length === 0 && (
            <div className="wl-empty">
              <p>No symbols yet</p>
              <p className="wl-empty-sub">Add symbols or import a TradingView .txt file</p>
            </div>
          )}
          {!selected && !loading && (
            <div className="wl-empty">
              <p>No watchlists</p>
              <p className="wl-empty-sub">Create one or import a .txt file from the menu</p>
            </div>
          )}
          {quotes.map((q) => {
            const tone = q.change !== null ? (q.change > 0 ? "positive" : q.change < 0 ? "negative" : "") : "";
            return (
              <div
                key={q.symbol}
                className={`wl-row ${tone}`}
                onClick={() => onSymbolClick?.(q.symbol)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => { if (e.key === "Enter") onSymbolClick?.(q.symbol); }}
              >
                <span className="wl-col-sym" title={q.symbol}>
                  <span className="wl-sym-name">{cleanDisplaySymbol(q.symbol, rankings)}</span>
                </span>
                <span className="wl-col-num">{formatPrice(q.last)}</span>
                <span className={`wl-col-num wl-chg ${tone}`}>{formatChange(q.change)}</span>
                <span className={`wl-col-num wl-chg ${tone}`}>{formatChangePct(q.change_percent)}</span>
                <button
                  type="button"
                  className="wl-remove-btn"
                  onClick={(e) => { e.stopPropagation(); void handleRemoveSymbol(q.symbol); }}
                  title={`Remove ${cleanDisplaySymbol(q.symbol, rankings)}`}
                >
                  ×
                </button>
              </div>
            );
          })}
          {/* Show symbols without quotes yet */}
          {selected && !quotesLoading && quotes.length === 0 && selected.symbols.length > 0 && selected.symbols.map((sym) => (
            <div key={sym} className="wl-row" onClick={() => onSymbolClick?.(sym)} role="button" tabIndex={0}>
              <span className="wl-col-sym">
                <span className="wl-sym-name">{cleanDisplaySymbol(sym, rankings)}</span>
              </span>
              <span className="wl-col-num">—</span>
              <span className="wl-col-num">—</span>
              <span className="wl-col-num">—</span>
              <button
                type="button"
                className="wl-remove-btn"
                onClick={(e) => { e.stopPropagation(); void handleRemoveSymbol(sym); }}
                title={`Remove ${cleanDisplaySymbol(sym, rankings)}`}
              >
                ×
              </button>
            </div>
          ))}
        </div>

        {error && <div className="wl-error">{error}</div>}

        {/* Hidden file input */}
        <input
          ref={fileInputRef}
          type="file"
          accept=".txt"
          style={{ display: "none" }}
          onChange={handleImport}
        />
      </aside>
    </>
  );
}
