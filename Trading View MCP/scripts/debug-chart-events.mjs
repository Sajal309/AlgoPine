#!/usr/bin/env node
import CDP from 'file:///Users/sajal/tradingview-mcp-jackson/node_modules/chrome-remote-interface/index.js';

const targets = await (await fetch('http://127.0.0.1:9222/json/list')).json();
const chart = targets.find(t => t.type === 'page' && /tradingview\.com\/chart/i.test(t.url));
const client = await CDP({ target: chart.id });
await client.Runtime.enable();

async function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

// Focus pane 0
await client.Runtime.evaluate({
  expression: `(function(){ var cwc=window.TradingViewApi._chartWidgetCollection; var charts=cwc.getAll(); if(charts[0]._mainDiv) charts[0]._mainDiv.click(); })()`,
});
await sleep(300);

// Set AUBANK
await client.Runtime.evaluate({
  expression: `(function(){ var chart=window.TradingViewApi._activeChartWidgetWV.value(); chart.setSymbol('NSE:AUBANK',{}); return new Promise(r=>setTimeout(r,7000)); })()`,
  awaitPromise: true,
});

// Open strategy tester
await client.Runtime.evaluate({
  expression: `(function(){ var bwb=window.TradingView&&window.TradingView.bottomWidgetBar; if(bwb&&typeof bwb.showWidget==='function') bwb.showWidget('backtesting'); })()`,
});
await sleep(2000);

// Click List of trades
await client.Runtime.evaluate({
  expression: `(function(){ var els=Array.from(document.querySelectorAll('*')); for(var i=0;i<els.length;i++){ var t=(els[i].textContent||'').trim(); if(t==='List of trades'||t==='List of Trades'){ var r=els[i].getBoundingClientRect(); if(r.width>0&&r.height>0){ els[i].click(); return true; } } } return false; })()`,
});
await sleep(5000);

// Read full report data including trades
const result = await client.Runtime.evaluate({
  expression: `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      var chart = charts[0];
      var model = chart.model();
      var dataSources = model.dataSources();
      for (var i = 0; i < dataSources.length; i++) {
        try {
          var ds = dataSources[i];
          var rd = ds._reportData;
          if (!rd) continue;
          return {
            studyName: ds.name ? ds.name() : '?',
            trades: rd.trades ? rd.trades.slice(0, 5).map(function(t){ return Object.assign({}, t); }) : null,
            filledOrders: rd.filledOrders ? rd.filledOrders.slice(0, 5).map(function(o){ return Object.assign({}, o); }) : null,
            performance: rd.performance ? Object.keys(rd.performance) : null,
            firstTradeIndex: rd.firstTradeIndex,
          };
        } catch(e) {}
      }
      return {noData: true};
    })()
  `,
  returnByValue: true,
});

console.log(JSON.stringify(result.result?.value, null, 2));

// Also get the model's time scale info to map bar index to timestamp
const timeScale = await client.Runtime.evaluate({
  expression: `
    (function() {
      var cwc = window.TradingViewApi._chartWidgetCollection;
      var charts = cwc.getAll();
      var chart = charts[0];
      var model = chart.model();
      var mainSeries = model.mainSeries();
      var bars = mainSeries.bars();
      return {
        firstIndex: bars.firstIndex(),
        lastIndex: bars.lastIndex(),
        resolution: mainSeries.resolution(),
      };
    })()
  `,
  returnByValue: true,
});
console.log('\nTime scale:', JSON.stringify(timeScale.result?.value, null, 2));

await client.close();
process.exit(0);
