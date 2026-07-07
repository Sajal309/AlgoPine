#!/usr/bin/env node

import { evaluate, disconnect } from 'file:///Users/sajal/tradingview-mcp-jackson/src/connection.js';

async function main() {
  const result = await evaluate(`
    (async function() {
      const wb = window.widgetbar;
      if (!wb) return { available: false };
      const before = {
        isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
        activeName: wb.layout ? wb.layout.activeName : null,
      };
      const attempts = [];

      function record(label, extra) {
        attempts.push({
          label,
          isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
          activeName: wb.layout ? wb.layout.activeName : null,
          ...extra,
        });
      }

      try {
        if (typeof wb.setPage === 'function') {
          wb.setPage('base');
          record('setPage(base)');
        }
      } catch (error) {
        record('setPage(base)', { error: error.message });
      }

      try {
        if (typeof wb.loadWidgets === 'function') {
          wb.loadWidgets();
          record('loadWidgets()');
        }
      } catch (error) {
        record('loadWidgets()', { error: error.message });
      }

      try {
        if (typeof wb.visible === 'function') {
          const value = wb.visible(true);
          record('visible(true)', { returnedType: typeof value, returnedCtor: value && value.constructor ? value.constructor.name : null });
        }
      } catch (error) {
        record('visible(true)', { error: error.message });
      }

      try {
        if (wb.layout) {
          wb.layout.visible = true;
          record('layout.visible = true');
        }
      } catch (error) {
        record('layout.visible = true', { error: error.message });
      }

      try {
        if (wb._visible && typeof wb._visible.readonly === 'function') {
          const ro = wb._visible.readonly();
          record('_visible.readonly()', { returnedType: typeof ro, returnedCtor: ro && ro.constructor ? ro.constructor.name : null });
        }
      } catch (error) {
        record('_visible.readonly()', { error: error.message });
      }

      await new Promise((resolve) => setTimeout(resolve, 300));

      return {
        available: true,
        before,
        after: {
          isVisible: typeof wb.isVisible === 'function' ? wb.isVisible() : null,
          activeName: wb.layout ? wb.layout.activeName : null,
        },
        attempts,
      };
    })()
  `, { awaitPromise: true });
  console.log(JSON.stringify(result, null, 2));
}

main()
  .catch((error) => {
    console.error(error?.message || String(error));
    process.exitCode = 1;
  })
  .finally(async () => {
    try {
      await disconnect();
    } catch {}
  });
