import { useEffect, useMemo, useRef } from "react";
import {
  CandlestickData,
  ColorType,
  CrosshairMode,
  HistogramData,
  IChartApi,
  IPriceLine,
  ISeriesApi,
  LineData,
  Time,
  createChart,
} from "lightweight-charts";

interface ChartViewProps {
  payload: Record<string, unknown> | null;
  analyticsSeries: Record<string, unknown> | null;
  selectedTrade: Record<string, unknown> | null;
  selectedTradeNo: number | null;
}

function toTime(value: string): Time {
  return Math.floor(new Date(value).getTime() / 1000) as Time;
}

export function ChartView({ payload, analyticsSeries, selectedTrade, selectedTradeNo }: ChartViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const selectedSpan = useMemo(() => {
    const spans = (payload?.position_spans as Array<Record<string, unknown>> | undefined) ?? [];
    return spans.find((span) => Number(span.trade_no) === selectedTradeNo) ?? null;
  }, [payload, selectedTradeNo]);

  useEffect(() => {
    if (!containerRef.current) {
      return;
    }
    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#131722" },
        textColor: "#b2b5be",
      },
      grid: {
        vertLines: { color: "#1f2937" },
        horzLines: { color: "#1f2937" },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: "#758696",
          labelBackgroundColor: "#2a2e39",
        },
        horzLine: {
          color: "#758696",
          labelBackgroundColor: "#2a2e39",
        },
      },
      width: containerRef.current.clientWidth,
      height: 560,
      rightPriceScale: {
        borderColor: "#2a2e39",
        scaleMargins: { top: 0.1, bottom: 0.24 },
      },
      timeScale: {
        borderColor: "#2a2e39",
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
      }
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !payload) {
      return;
    }

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#22ab94",
      downColor: "#f23645",
      borderVisible: false,
      wickUpColor: "#22ab94",
      wickDownColor: "#f23645",
      priceLineColor: "#758696",
      lastValueVisible: true,
    });
    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
      color: "#434651",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    const candles = ((payload.candles as Array<Record<string, unknown>>) ?? []).map((bar) => ({
      time: toTime(String(bar.timestamp)),
      open: Number(bar.open),
      high: Number(bar.high),
      low: Number(bar.low),
      close: Number(bar.close),
    })) as CandlestickData[];
    candleSeries.setData(candles);

    const candleMap = new Map<string, CandlestickData>();
    candles.forEach((bar) => {
      candleMap.set(String(bar.time), bar);
    });

    const volume = ((payload.volume as Array<Record<string, unknown>>) ?? []).map((bar) => {
      const matchingCandle = candleMap.get(String(toTime(String(bar.time))));
      const isUpBar = matchingCandle ? matchingCandle.close >= matchingCandle.open : true;
      return {
        time: toTime(String(bar.time)),
        value: Number(bar.value),
        color: isUpBar ? "rgba(34, 171, 148, 0.38)" : "rgba(242, 54, 69, 0.38)",
      };
    }) as HistogramData[];
    volumeSeries.setData(volume);

    const overlaySeries = (((payload.overlay_indicator_series as Array<Record<string, unknown>>) ?? [])).map((series) => {
      const line = chart.addLineSeries({
        color: String(series.color ?? "#2962ff"),
        lineWidth: 2,
        lastValueVisible: true,
        priceLineVisible: false,
      });
      const points = ((series.points as Array<Record<string, unknown>>) ?? []).map((point) => ({
        time: toTime(String(point.time)),
        value: Number(point.value),
      })) as LineData[];
      line.setData(points);
      return line;
    });

    const equitySeries = maybeAddEquitySeries(chart, analyticsSeries);

    const markers = ((payload.entry_exit_markers as Array<Record<string, unknown>>) ?? []).map((marker) => {
      const isSelectedTradeMarker = selectedTradeNo !== null && String(marker.id).startsWith(`${selectedTradeNo}-`);
      return {
        time: toTime(String(marker.time)),
        position: marker.position as "aboveBar" | "belowBar" | "inBar",
        color: isSelectedTradeMarker ? "#f5c542" : String(marker.color),
        shape: marker.shape as "arrowUp" | "arrowDown" | "circle" | "square",
        text: String(marker.text),
      };
    });
    candleSeries.setMarkers(markers);

    const priceLines = addPriceLines(candleSeries, payload, selectedTrade);

    if (selectedSpan) {
      const firstVisible = candles[0] ? Number(candles[0].time) : 0;
      const from = Math.max(Number(toTime(String(selectedSpan.start))) - 6 * 60 * 60, firstVisible);
      const to = Number(toTime(String(selectedSpan.end))) + 6 * 60 * 60;
      chart.timeScale().setVisibleRange({ from: from as Time, to: to as Time });
    } else {
      chart.timeScale().fitContent();
    }

    return () => {
      priceLines.forEach((line) => candleSeries.removePriceLine(line));
      chart.removeSeries(candleSeries);
      chart.removeSeries(volumeSeries);
      overlaySeries.forEach((series) => chart.removeSeries(series));
      if (equitySeries) {
        chart.removeSeries(equitySeries);
      }
    };
  }, [analyticsSeries, payload, selectedSpan, selectedTrade, selectedTradeNo]);

  return <div className="chart-shell" ref={containerRef} />;
}

function maybeAddEquitySeries(chart: IChartApi, analyticsSeries: Record<string, unknown> | null): ISeriesApi<"Line"> | null {
  const points = ((analyticsSeries?.equity_curve as Array<Record<string, unknown>> | undefined) ?? []).map((point) => ({
    time: toTime(String(point.timestamp)),
    value: Number(point.equity_percent),
  })) as LineData[];
  if (points.length === 0) {
    return null;
  }
  const line = chart.addLineSeries({
    color: "rgba(245, 197, 66, 0.95)",
    lineWidth: 2,
    priceScaleId: "left",
    priceLineVisible: false,
    lastValueVisible: true,
    lineStyle: 2,
  });
  chart.priceScale("left").applyOptions({
    visible: true,
    borderColor: "#2a2e39",
    scaleMargins: { top: 0.08, bottom: 0.72 },
  });
  line.setData(points);
  return line;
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
      color: String(level.color ?? "rgba(41, 98, 255, 0.65)"),
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: String(level.label ?? "Level"),
    }));
  });
  if (selectedTrade) {
    priceLines.push(candleSeries.createPriceLine({
      price: Number(selectedTrade.entry_price),
      color: "rgba(34, 171, 148, 0.9)",
      lineWidth: 1,
      lineStyle: 0,
      axisLabelVisible: true,
      title: "Entry",
    }));
    priceLines.push(candleSeries.createPriceLine({
      price: Number(selectedTrade.exit_price),
      color: "rgba(242, 54, 69, 0.9)",
      lineWidth: 1,
      lineStyle: 0,
      axisLabelVisible: true,
      title: "Exit",
    }));
  }
  return priceLines;
}
