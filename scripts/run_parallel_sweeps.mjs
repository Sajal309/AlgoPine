#!/usr/bin/env node

import { exec, execSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';

const OUTPUT_DIR = '/Users/sajal/Documents/AlgoPine/data/nifty50_permutations_backtests';
const FINAL_CSV = join(OUTPUT_DIR, 'nifty_sweep_365_days.csv');

// Configuration
const numInstances = 10;
const totalCombinations = 217800;
const chunkSize = Math.ceil(totalCombinations / numInstances); // 21,780 each

const CONFIGS = Array.from({ length: numInstances }, (_, i) => {
  const port = 9222 + i;
  const start = i * chunkSize;
  const end = Math.min(start + chunkSize, totalCombinations);
  return { port, start, end };
});

async function sleep(ms) {
  return new Promise(r => setTimeout(r, ms));
}

// Promisified exec for spawning processes without blocking main loop
function runProcess(cmd) {
  return new Promise((resolve, reject) => {
    const child = exec(cmd, (error, stdout, stderr) => {
      if (error) {
        reject(error);
      } else {
        resolve({ stdout, stderr });
      }
    });
    // Pipe outputs to main console with prefix
    child.stdout.on('data', data => {
      process.stdout.write(data);
    });
    child.stderr.on('data', data => {
      process.stderr.write(data);
    });
  });
}

async function main() {
  const args = process.argv.slice(2);
  const isDryRun = args.includes('--dry-run');

  console.log(`=== STARTING PARALLEL SWEEPS ===`);
  console.log(`Dry-run mode: ${isDryRun}`);

  // 1. Launch TradingView windows on each port sequentially to prevent macOS window/focus race conditions
  for (const cfg of CONFIGS) {
    console.log(`\nLaunching TradingView instance on port ${cfg.port}...`);
    try {
      execSync(`bash /Users/sajal/Documents/AlgoPine/scripts/ensure_tradingview_debug.sh ${cfg.port} --force`, { stdio: 'inherit' });
      console.log(`  TradingView instance on port ${cfg.port} is ready.`);
      await sleep(3000); // Wait between launches for macOS stability
    } catch (err) {
      console.error(`Failed to launch TradingView on port ${cfg.port}:`, err.message);
      process.exit(1);
    }
  }

  // 2. Start parallel backtest sweeps
  console.log(`\nStarting parallel sweep runs...`);
  const promises = CONFIGS.map(cfg => {
    const dryRunArg = isDryRun ? '--dry-run' : '';
    const cmd = `node scripts/nifty_deep_backtest_grid.mjs --port ${cfg.port} --index-start ${cfg.start} --index-end ${cfg.end} ${dryRunArg}`;
    console.log(`  Running command: ${cmd}`);
    return runProcess(cmd).catch(err => {
      console.error(`Error in run on port ${cfg.port}:`, err.message);
      return null;
    });
  });

  // Wait for all to finish
  await Promise.all(promises);
  console.log(`\nAll parallel sweep processes have completed.`);

  // 3. Merge CSV results
  console.log(`\nMerging CSV results...`);
  let header = '';
  const rows = [];

  for (const cfg of CONFIGS) {
    const csvFileName = cfg.port === 9222 ? 'nifty_sweep_365_days.csv' : `nifty_sweep_365_days_${cfg.port}.csv`;
    const path = join(OUTPUT_DIR, csvFileName);

    if (existsSync(path)) {
      const content = readFileSync(path, 'utf8').trim();
      const lines = content.split('\n');
      if (lines.length > 0) {
        if (!header && lines[0].includes('Pivot Length')) {
          header = lines[0] + '\n';
        }
        // Save the rows (excluding headers)
        for (let j = 1; j < lines.length; j++) {
          if (lines[j].trim()) {
            rows.push(lines[j]);
          }
        }
      }
      // Delete temporary port CSVs if port is not 9222
      if (cfg.port !== 9222) {
        try {
          rmSync(path);
          console.log(`  Removed temporary file: ${path}`);
        } catch (_) {}
      }
    }
  }

  if (header && rows.length > 0) {
    const mergedContent = header + rows.join('\n') + '\n';
    writeFileSync(FINAL_CSV, mergedContent, 'utf8');
    console.log(`\nSuccessfully merged all results into: ${FINAL_CSV}`);
    console.log(`Total rows collected: ${rows.length}`);
  } else {
    console.warn(`No CSV data was successfully collected to merge.`);
  }

  console.log(`\n=== PARALLEL SWEEPS COMPLETED ===`);
}

main().catch(err => {
  console.error('Crash in parallel sweeps controller:', err);
  process.exit(1);
});
