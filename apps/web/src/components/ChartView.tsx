import { PointerEvent as ReactPointerEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickData,
  ColorType,
  CrosshairMode,
  HistogramData,
  IChartApi,
  IPriceLine,
  ISeriesApi,
  LineData,
  LogicalRange,
  Time,
  createChart,
} from "lightweight-charts";

interface ChartViewProps {
  payload: Record<string, unknown> | null;
  analyticsSeries: Record<string, unknown> | null;
  selectedTrade: Record<string, unknown> | null;
  selectedTradeNo: number | null;
}

type DrawingTool = "cursor" | "measure" | "long" | "short" | "rect" | "line" | "hline" | "fib";

interface DrawingPoint {
  x: number;
  y: number;
  price: number | null;
  time: string | null;
}

interface Drawing {
  id: string;
  tool: DrawingTool;
  start: DrawingPoint;
  end: DrawingPoint;
}

interface RenderedZone {
  id: string;
  kind: string;
  x: number;
  y: number;
  width: number;
  height: number;
  label: string;
  color: string;
}

interface RenderedTradeSpan {
  id: string;
  tradeNo: number;
  x: number;
  width: number;
  side: string;
  selected: boolean;
}

const DRAWING_TOOLS: Array<{ key: DrawingTool; label: string; title: string }> = [
  { key: "cursor", label: "X", title: "Crosshair / pan" },
  { key: "measure", label: "M", title: "Measure move" },
  { key: "long", label: "L", title: "Long position" },
  { key: "short", label: "S", title: "Short position" },
  { key: "rect", label: "Box", title: "Box / rectangle" },
  { key: "line", label: "/", title: "Trend line" },
  { key: "hline", label: "H", title: "Horizontal line" },
  { key: "fib", label: "Fib", title: "Fibonacci retracement" },
];

const chartNumberFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
});

function toTime(value: string): Time {
  return Math.floor(new Date(value).getTime() / 1000) as Time;
}

function sortByChartTime<T extends { time: Time }>(items: T[]): T[] {
  return [...items].sort((left, right) => Number(left.time) - Number(right.time));
}

function chartCoordinate(value: unknown): Time | null {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  const timestamp = Number(toTime(String(value)));
  return Number.isFinite(timestamp) ? (timestamp as Time) : null;
}

function makeDrawingId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function formatDrawingPrice(value: number | null): string {
  return value === null ? "n/a" : chartNumberFormatter.format(value);
}

function renderDrawing(drawing: Drawing) {
  const { start, end, tool } = drawing;
  const minX = Math.min(start.x, end.x);
  const maxX = Math.max(start.x, end.x);
  const minY = Math.min(start.y, end.y);
  const maxY = Math.max(start.y, end.y);
  const width = Math.max(1, maxX - minX);
  const height = Math.max(1, maxY - minY);
  const delta = start.price !== null && end.price !== null ? end.price - start.price : null;
  const pct = delta !== null && start.price ? (delta / start.price) * 100 : null;
  const labelX = Math.min(maxX + 8, 3900);
  const labelY = Math.max(22, minY - 8);

  if (tool === "rect") {
    return (
      <g key={drawing.id}>
        <rect className="chart-drawing-rect" x={minX} y={minY} width={width} height={height} />
      </g>
    );
  }

  if (tool === "hline") {
    return (
      <g key={drawing.id}>
        <line className="chart-drawing-hline" x1={0} y1={start.y} x2={4000} y2={start.y} />
        <text className="chart-drawing-label" x={Math.max(14, start.x + 8)} y={start.y - 8}>
          {formatDrawingPrice(start.price)}
        </text>
      </g>
    );
  }

  if (tool === "fib") {
    const ratios = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
    return (
      <g key={drawing.id}>
        {ratios.map((ratio) => {
          const y = start.y + (end.y - start.y) * ratio;
          return (
            <g key={ratio}>
              <line className="chart-drawing-fib" x1={minX} y1={y} x2={maxX} y2={y} />
              <text className="chart-drawing-label" x={maxX + 8} y={y - 5}>
                {(ratio * 100).toFixed(ratio === 0 || ratio === 1 ? 0 : 1)}%
              </text>
            </g>
          );
        })}
      </g>
    );
  }

  if (tool === "long" || tool === "short") {
    const isLong = tool === "long";
    const targetTop = isLong ? minY : start.y;
    const targetHeight = isLong ? Math.max(1, start.y - minY) : Math.max(1, maxY - start.y);
    const stopTop = isLong ? start.y : minY;
    const stopHeight = isLong ? Math.max(1, maxY - start.y) : Math.max(1, start.y - minY);
    const sideLabel = isLong ? "Long" : "Short";
    return (
      <g key={drawing.id}>
        <rect className="chart-position-profit" x={minX} y={targetTop} width={width} height={targetHeight} />
        <rect className="chart-position-risk" x={minX} y={stopTop} width={width} height={stopHeight} />
        <line className="chart-position-entry" x1={minX} y1={start.y} x2={maxX} y2={start.y} />
        <text className="chart-drawing-label strong" x={labelX} y={start.y - 8}>
          {sideLabel} {formatDrawingPrice(start.price)}
        </text>
      </g>
    );
  }

  return (
    <g key={drawing.id}>
      <line className={tool === "measure" ? "chart-drawing-measure" : "chart-drawing-line"} x1={start.x} y1={start.y} x2={end.x} y2={end.y} />
      {tool === "measure" ? (
        <text className="chart-drawing-label strong" x={labelX} y={labelY}>
          {delta === null ? "Measure" : `${delta >= 0 ? "+" : ""}${formatDrawingPrice(delta)}${pct === null ? "" : ` (${pct.toFixed(2)}%)`}`}
        </text>
      ) : null}
    </g>
  );
}

const chartTheme = {
  background: "#151515",
  text: "rgba(249, 250, 251, 0.7)",
  grid: "rgba(255, 255, 255, 0.055)",
  border: "rgba(255, 255, 255, 0.1)",
  accent: "#52c482",
  accentLine: "rgba(82, 196, 130, 0.82)",
  neutralLine: "rgba(249, 250, 251, 0.72)",
  up: "#52c482",
  down: "#e0524d",
  volumeUp: "rgba(82, 196, 130, 0.22)",
  volumeDown: "rgba(224, 82, 77, 0.22)",
};

export function ChartView({ payload, analyticsSeries, selectedTrade, selectedTradeNo }: ChartViewProps) {
  const shellRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const [activeTool, setActiveTool] = useState<DrawingTool>("cursor");
  const [drawings, setDrawings] = useState<Drawing[]>([]);
  const [draftDrawing, setDraftDrawing] = useState<Drawing | null>(null);
  const [crosshair, setCrosshair] = useState<{ x: number; y: number } | null>(null);
  const [renderedZones, setRenderedZones] = useState<RenderedZone[]>([]);
  const [renderedTradeSpans, setRenderedTradeSpans] = useState<RenderedTradeSpan[]>([]);
  const [priceScaleVisible, setPriceScaleVisible] = useState(true);
  const chartMode = String(payload?.chart_mode ?? "algopine_local_chart");
  const remoteIndicators = ((payload?.remote_indicator_instances as Array<Record<string, unknown>> | undefined) ?? []);
  const selectedSpan = useMemo(() => {
    const spans = (payload?.position_spans as Array<Record<string, unknown>> | undefined) ?? [];
    return spans.find((span) => Number(span.trade_no) === selectedTradeNo) ?? null;
  }, [payload, selectedTradeNo]);

  useEffect(() => {
    if (!containerRef.current || chartMode === "tradingview_linked_chart") {
      return;
    }
    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: chartTheme.background },
        textColor: chartTheme.text,
      },
      grid: {
        vertLines: { color: chartTheme.grid },
        horzLines: { color: chartTheme.grid },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: chartTheme.accentLine,
          labelBackgroundColor: chartTheme.accent,
        },
        horzLine: {
          color: chartTheme.accentLine,
          labelBackgroundColor: chartTheme.accent,
        },
      },
      width: containerRef.current.clientWidth,
      height: containerRef.current.clientHeight || 560,
      leftPriceScale: {
        visible: false,
        borderColor: chartTheme.border,
      },
      rightPriceScale: {
        visible: priceScaleVisible,
        borderColor: chartTheme.border,
        scaleMargins: { top: 0.1, bottom: 0.24 },
      },
      timeScale: {
        borderColor: chartTheme.border,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        barSpacing: 10,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: true,
      },
    });
    chartRef.current = chart;

    const resizeObserver = new ResizeObserver((entries) => {
      const target = entries[0];
      if (target) {
        chart.applyOptions({ width: target.contentRect.width });
        chart.applyOptions({ height: target.contentRect.height || 560 });
      }
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
    };
  }, [chartMode]);

  useEffect(() => {
    chartRef.current?.applyOptions({
      rightPriceScale: {
        visible: priceScaleVisible,
        borderColor: chartTheme.border,
        scaleMargins: { top: 0.1, bottom: 0.24 },
      },
    });
  }, [priceScaleVisible]);

  const pointFromEvent = (event: ReactPointerEvent<HTMLDivElement>): DrawingPoint => {
    const rect = shellRef.current?.getBoundingClientRect();
    const x = rect ? event.clientX - rect.left : event.clientX;
    const y = rect ? event.clientY - rect.top : event.clientY;
    const price = candleSeriesRef.current?.coordinateToPrice(y) ?? null;
    const time = chartRef.current?.timeScale().coordinateToTime(x);
    return {
      x,
      y,
      price: typeof price === "number" && Number.isFinite(price) ? price : null,
      time: time ? String(time) : null,
    };
  };

  const handleChartPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const point = pointFromEvent(event);
    setCrosshair({ x: point.x, y: point.y });
    if (draftDrawing) {
      setDraftDrawing({ ...draftDrawing, end: activeTool === "hline" ? { ...point, y: draftDrawing.start.y, price: draftDrawing.start.price } : point });
    }
  };

  const handleDrawingPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (activeTool === "cursor") {
      return;
    }
    event.preventDefault();
    const point = pointFromEvent(event);
    const start = activeTool === "hline" ? { ...point, y: point.y } : point;
    setDraftDrawing({ id: makeDrawingId(), tool: activeTool, start, end: start });
  };

  const handleDrawingPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!draftDrawing) {
      return;
    }
    const point = pointFromEvent(event);
    const finalDrawing = {
      ...draftDrawing,
      end: draftDrawing.tool === "hline" ? { ...point, y: draftDrawing.start.y, price: draftDrawing.start.price } : point,
    };
    setDrawings((current) => [...current, finalDrawing]);
    setDraftDrawing(null);
  };

  const shiftLogicalRange = (direction: -1 | 1) => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    const timeScale = chart.timeScale();
    const range = timeScale.getVisibleLogicalRange();
    if (!range) {
      return;
    }
    const width = range.to - range.from;
    const step = Math.max(4, width * 0.18);
    timeScale.setVisibleLogicalRange({
      from: range.from + step * direction,
      to: range.to + step * direction,
    } as LogicalRange);
  };

  const zoomLogicalRange = (direction: -1 | 1) => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    const timeScale = chart.timeScale();
    const range = timeScale.getVisibleLogicalRange();
    if (!range) {
      return;
    }
    const center = (range.from + range.to) / 2;
    const width = Math.max(12, range.to - range.from);
    const nextWidth = direction > 0 ? Math.max(8, width * 0.72) : width * 1.35;
    timeScale.setVisibleLogicalRange({
      from: center - nextWidth / 2,
      to: center + nextWidth / 2,
    } as LogicalRange);
  };

  const resetChartView = () => {
    chartRef.current?.timeScale().fitContent();
  };

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !payload || chartMode === "tradingview_linked_chart") {
      return;
    }

    const candleSeries = chart.addCandlestickSeries({
      upColor: chartTheme.up,
      downColor: chartTheme.down,
      borderVisible: false,
      wickUpColor: chartTheme.up,
      wickDownColor: chartTheme.down,
      priceLineColor: chartTheme.neutralLine,
      lastValueVisible: true,
    });
    candleSeriesRef.current = candleSeries;
    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
      color: "rgba(255, 255, 255, 0.12)",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    const candles = sortByChartTime(((payload.candles as Array<Record<string, unknown>>) ?? []).map((bar) => ({
      time: toTime(String(bar.timestamp)),
      open: Number(bar.open),
      high: Number(bar.high),
      low: Number(bar.low),
      close: Number(bar.close),
    })) as CandlestickData[]);
    candleSeries.setData(candles);

    const candleMap = new Map<string, CandlestickData>();
    candles.forEach((bar) => {
      candleMap.set(String(bar.time), bar);
    });

    const volume = sortByChartTime(((payload.volume as Array<Record<string, unknown>>) ?? []).map((bar) => {
      const matchingCandle = candleMap.get(String(toTime(String(bar.time))));
      const isUpBar = matchingCandle ? matchingCandle.close >= matchingCandle.open : true;
      return {
        time: toTime(String(bar.time)),
        value: Number(bar.value),
        color: isUpBar ? chartTheme.volumeUp : chartTheme.volumeDown,
      };
    }) as HistogramData[]);
    volumeSeries.setData(volume);

    const overlaySeries = (((payload.overlay_indicator_series as Array<Record<string, unknown>>) ?? [])).map((series) => {
      const line = chart.addLineSeries({
        color: String(series.color ?? chartTheme.accent),
        lineWidth: 2,
        lastValueVisible: true,
        priceLineVisible: false,
      });
      const points = sortByChartTime(((series.points as Array<Record<string, unknown>>) ?? []).map((point) => ({
        time: toTime(String(point.time)),
        value: Number(point.value),
      })) as LineData[]);
      line.setData(points);
      return line;
    });

    const markers = sortByChartTime(((payload.entry_exit_markers as Array<Record<string, unknown>>) ?? []).map((marker) => {
      const isSelectedTradeMarker = selectedTradeNo !== null && String(marker.id).startsWith(`${selectedTradeNo}-`);
      return {
        time: toTime(String(marker.time)),
        position: marker.position as "aboveBar" | "belowBar" | "inBar",
        color: isSelectedTradeMarker ? chartTheme.accent : String(marker.color),
        shape: marker.shape as "arrowUp" | "arrowDown" | "circle" | "square",
        text: String(marker.text),
      };
    }));
    candleSeries.setMarkers(markers);

    const priceLines = addPriceLines(candleSeries, payload, selectedTrade);
    const zoneAnnotations = (payload.zone_annotations as Array<Record<string, unknown>> | undefined) ?? [];
    const positionSpans = (payload.position_spans as Array<Record<string, unknown>> | undefined) ?? [];
    let zoneFrame = 0;
    const renderZones = () => {
      const nextZones: RenderedZone[] = [];
      const nextTradeSpans: RenderedTradeSpan[] = [];
      const chartWidth = containerRef.current?.clientWidth ?? 0;
      const chartHeight = containerRef.current?.clientHeight ?? 0;
      const seenTradeSpans = new Set<string>();
      positionSpans.forEach((span, index) => {
        const startTime = chartCoordinate(span.start ?? span.entry_timestamp ?? span.time);
        const endTime = chartCoordinate(span.end ?? span.exit_timestamp ?? span.start ?? span.entry_timestamp ?? span.time);
        if (startTime === null || endTime === null) {
          return;
        }
        const startX = chart.timeScale().timeToCoordinate(startTime);
        const endX = chart.timeScale().timeToCoordinate(endTime);
        if (
          typeof startX !== "number"
          || typeof endX !== "number"
          || !Number.isFinite(startX)
          || !Number.isFinite(endX)
        ) {
          return;
        }
        const minX = Math.min(startX, endX);
        const maxX = Math.max(startX, endX);
        if (chartWidth > 0 && (maxX < -24 || minX > chartWidth + 24)) {
          return;
        }
        const tradeNo = Number(span.trade_no ?? index + 1);
        const key = `${tradeNo}-${String(span.start ?? "")}-${String(span.end ?? "")}`;
        if (seenTradeSpans.has(key)) {
          return;
        }
        seenTradeSpans.add(key);
        nextTradeSpans.push({
          id: key,
          tradeNo,
          x: minX,
          width: Math.max(10, maxX - minX),
          side: String(span.side ?? "long"),
          selected: selectedTradeNo === tradeNo,
        });
      });
      zoneAnnotations.forEach((zone, index) => {
        const startTime = chartCoordinate(zone.start_time ?? zone.start ?? zone.time);
        const endTime = chartCoordinate(zone.end_time ?? zone.end ?? zone.start_time ?? zone.start ?? zone.time);
        const topValue = Number(zone.top ?? zone.high);
        const bottomValue = Number(zone.bottom ?? zone.low);
        if (startTime === null || endTime === null || !Number.isFinite(topValue) || !Number.isFinite(bottomValue)) {
          return;
        }
        const startX = chart.timeScale().timeToCoordinate(startTime);
        const endX = chart.timeScale().timeToCoordinate(endTime);
        const topY = candleSeries.priceToCoordinate(Math.max(topValue, bottomValue));
        const bottomY = candleSeries.priceToCoordinate(Math.min(topValue, bottomValue));
        if (
          typeof startX !== "number"
          || typeof endX !== "number"
          || typeof topY !== "number"
          || typeof bottomY !== "number"
          || !Number.isFinite(startX)
          || !Number.isFinite(endX)
          || !Number.isFinite(topY)
          || !Number.isFinite(bottomY)
        ) {
          return;
        }
        const minX = Math.min(startX, endX);
        const maxX = Math.max(startX, endX);
        const minY = Math.min(topY, bottomY);
        const maxY = Math.max(topY, bottomY);
        if (
          (chartWidth > 0 && (maxX < -24 || minX > chartWidth + 24))
          || (chartHeight > 0 && (maxY < -24 || minY > chartHeight + 24))
        ) {
          return;
        }
        nextZones.push({
          id: String(zone.id ?? `zone-${index}`),
          kind: String(zone.kind ?? "setup"),
          x: minX,
          y: minY,
          width: Math.max(8, maxX - minX),
          height: Math.max(4, maxY - minY),
          label: String(zone.label ?? ""),
          color: String(zone.color ?? chartTheme.accent),
        });
      });
      const denseView = nextZones.length > 28;
      setRenderedZones(nextZones.map((zone) => {
        const tradeImpulseOrEntry = zone.kind.includes("impulse_trade") || zone.kind.includes("entry_zone_trade");
        return {
          ...zone,
          label: !denseView || tradeImpulseOrEntry ? zone.label : "",
        };
      }));
      setRenderedTradeSpans(nextTradeSpans);
    };
    const scheduleZoneRender = () => {
      cancelAnimationFrame(zoneFrame);
      zoneFrame = requestAnimationFrame(renderZones);
    };

    if (selectedSpan) {
      const firstVisible = candles[0] ? Number(candles[0].time) : 0;
      const from = Math.max(Number(toTime(String(selectedSpan.start))) - 6 * 60 * 60, firstVisible);
      const to = Number(toTime(String(selectedSpan.end))) + 6 * 60 * 60;
      chart.timeScale().setVisibleRange({ from: from as Time, to: to as Time });
    } else {
      chart.timeScale().fitContent();
    }
    scheduleZoneRender();
    chart.timeScale().subscribeVisibleLogicalRangeChange(scheduleZoneRender);
    window.addEventListener("resize", scheduleZoneRender);

    return () => {
      cancelAnimationFrame(zoneFrame);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(scheduleZoneRender);
      window.removeEventListener("resize", scheduleZoneRender);
      setRenderedZones([]);
      setRenderedTradeSpans([]);
      priceLines.forEach((line) => candleSeries.removePriceLine(line));
      chart.removeSeries(candleSeries);
      chart.removeSeries(volumeSeries);
      overlaySeries.forEach((series) => chart.removeSeries(series));
      candleSeriesRef.current = null;
    };
  }, [analyticsSeries, chartMode, payload, selectedSpan, selectedTrade, selectedTradeNo]);

  if (chartMode === "tradingview_linked_chart") {
    const linkStatus = String(payload?.tradingview_link_status ?? "reconnect_required");
    const widgetUrl = String(payload?.tradingview_widget_url ?? "");
    const chartUrl = String(payload?.tradingview_chart_url ?? "");
    return (
      <div className="chart-shell linked-chart-shell">
        <div className="linked-chart-head">
          <div>
            <strong>TradingView Linked Chart</strong>
            <p>{linkStatus === "ready" ? "Remote indicators are attached through the dedicated TradingView session." : "TradingView session required to complete remote indicator sync."}</p>
          </div>
          <div className="chart-chip-row">
            <span className="chart-chip">{remoteIndicators.length} remote indicators</span>
            {chartUrl ? (
              <a className="chart-chip link-chip" href={chartUrl} target="_blank" rel="noreferrer">
                Open TradingView
              </a>
            ) : null}
          </div>
        </div>
        {remoteIndicators.length > 0 ? (
          <div className="chart-chip-row remote-chip-row">
            {remoteIndicators.map((instance) => (
              <span key={String(instance.id)} className="chart-chip indicator-chip">
                {String(instance.display_name ?? instance.remote_binding_id ?? instance.indicator_id ?? "Indicator")}
              </span>
            ))}
          </div>
        ) : null}
        {widgetUrl ? (
          <iframe
            className="linked-chart-frame"
            src={widgetUrl}
            title="TradingView linked chart"
          />
        ) : (
          <div className="empty-copy">Launch the dedicated TradingView session to view the linked chart.</div>
        )}
      </div>
    );
  }

  const visibleDrawings = draftDrawing ? [...drawings, draftDrawing] : drawings;

  return (
    <div
      className={`chart-shell chart-drawing-shell ${activeTool === "cursor" ? "cursor-mode" : "drawing-mode"}`}
      ref={shellRef}
      onPointerMove={handleChartPointerMove}
      onPointerLeave={() => {
        setCrosshair(null);
        setDraftDrawing(null);
      }}
    >
      <div className="chart-drawing-toolbar" aria-label="Chart drawing tools">
        {DRAWING_TOOLS.map((tool) => (
          <button
            key={tool.key}
            type="button"
            className={`chart-tool-button ${activeTool === tool.key ? "active" : ""}`}
            title={tool.title}
            aria-label={tool.title}
            aria-pressed={activeTool === tool.key}
            onClick={() => setActiveTool(tool.key)}
          >
            {tool.label}
          </button>
        ))}
        <button
          type="button"
          className={`chart-tool-button wide ${priceScaleVisible ? "active" : ""}`}
          title="Toggle price scale"
          aria-label="Toggle price scale"
          aria-pressed={priceScaleVisible}
          onClick={() => setPriceScaleVisible((current) => !current)}
        >
          Scale
        </button>
        <button
          type="button"
          className="chart-tool-button wide"
          title="Clear drawings"
          aria-label="Clear drawings"
          disabled={drawings.length === 0}
          onClick={() => setDrawings([])}
        >
          Clear
        </button>
      </div>
      <div className="chart-canvas-host" ref={containerRef} />
      <div className="chart-nav-controls" aria-label="Chart navigation controls">
        <button type="button" title="Pan left" aria-label="Pan left" onClick={() => shiftLogicalRange(-1)}>{"<"}</button>
        <button type="button" title="Zoom out" aria-label="Zoom out" onClick={() => zoomLogicalRange(-1)}>-</button>
        <button type="button" title="Zoom in" aria-label="Zoom in" onClick={() => zoomLogicalRange(1)}>+</button>
        <button type="button" title="Pan right" aria-label="Pan right" onClick={() => shiftLogicalRange(1)}>{">"}</button>
        <button type="button" title="Reset chart view" aria-label="Reset chart view" onClick={resetChartView}>R</button>
      </div>
      {crosshair ? (
        <div className="chart-crosshair-layer" aria-hidden="true">
          <span className="chart-crosshair-line vertical" style={{ left: crosshair.x }} />
          <span className="chart-crosshair-line horizontal" style={{ top: crosshair.y }} />
        </div>
      ) : null}
      <svg className="chart-drawing-overlay" aria-hidden="true">
        {renderedTradeSpans.map((span) => (
          <g key={span.id}>
            <rect
              className={`chart-trade-span ${span.side.toLowerCase()} ${span.selected ? "selected" : ""}`}
              x={span.x}
              y={0}
              width={span.width}
              height="100%"
            />
            <line
              className={`chart-trade-span-line ${span.selected ? "selected" : ""}`}
              x1={span.x}
              y1={0}
              x2={span.x}
              y2="100%"
            />
            <text className={`chart-trade-span-label ${span.selected ? "selected" : ""}`} x={Math.max(8, span.x + 3)} y={22}>
              T{span.tradeNo}
            </text>
          </g>
        ))}
        {renderedZones.map((zone) => (
          <g key={zone.id}>
            <rect
              className={`chart-zone-annotation ${zone.kind}`}
              x={zone.x}
              y={zone.y}
              width={zone.width}
              height={zone.height}
              style={{ stroke: zone.color, fill: zone.color }}
            />
            {zone.label ? (
              <text className="chart-zone-label" x={Math.max(8, zone.x + 6)} y={Math.max(18, zone.y - 6)}>
                {zone.label}
              </text>
            ) : null}
          </g>
        ))}
        {visibleDrawings.map(renderDrawing)}
      </svg>
      <div
        className="chart-drawing-hit-layer"
        onPointerDown={handleDrawingPointerDown}
        onPointerUp={handleDrawingPointerUp}
      />
    </div>
  );
}

function addPriceLines(
  candleSeries: ISeriesApi<"Candlestick">,
  payload: Record<string, unknown>,
  selectedTrade: Record<string, unknown> | null,
): IPriceLine[] {
  const priceLines: IPriceLine[] = [];
  const levels = ((payload.horizontal_levels as Array<Record<string, unknown>> | undefined) ?? []).slice(0, 6);
  levels.forEach((level) => {
    if (level.value === undefined || level.value === null) {
      return;
    }
    priceLines.push(candleSeries.createPriceLine({
      price: Number(level.value),
      color: String(level.color ?? chartTheme.accentLine),
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: String(level.label ?? "Level"),
    }));
  });
  if (selectedTrade) {
    priceLines.push(candleSeries.createPriceLine({
      price: Number(selectedTrade.entry_price),
      color: chartTheme.accentLine,
      lineWidth: 1,
      lineStyle: 0,
      axisLabelVisible: true,
      title: "Entry",
    }));
    priceLines.push(candleSeries.createPriceLine({
      price: Number(selectedTrade.exit_price),
      color: chartTheme.neutralLine,
      lineWidth: 1,
      lineStyle: 0,
      axisLabelVisible: true,
      title: "Exit",
    }));
    const initialStop = Number(selectedTrade.initial_stop ?? selectedTrade.stop_price ?? selectedTrade.stop_loss);
    if (Number.isFinite(initialStop) && initialStop > 0) {
      priceLines.push(candleSeries.createPriceLine({
        price: initialStop,
        color: "#e0524d",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "Initial SL",
      }));
    }
    const targetPrice = Number(selectedTrade.target_price ?? selectedTrade.target);
    if (Number.isFinite(targetPrice) && targetPrice > 0) {
      priceLines.push(candleSeries.createPriceLine({
        price: targetPrice,
        color: "#52c482",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "Target",
      }));
    }
    const baseLow = Number(selectedTrade.base_low ?? selectedTrade.impulse_base_low);
    if (Number.isFinite(baseLow) && baseLow > 0) {
      priceLines.push(candleSeries.createPriceLine({
        price: baseLow,
        color: "rgba(249, 250, 251, 0.58)",
        lineWidth: 1,
        lineStyle: 1,
        axisLabelVisible: true,
        title: "Impulse low",
      }));
    }
  }
  return priceLines;
}
