#!/usr/bin/env python3
import os
import sys
import json
import pandas as pd

def read_json_safe(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"Warning: Failed to read JSON from {path}: {e}")
        return default

def write_json_safe(path, obj):
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f, indent=2)
    except Exception as e:
        print(f"Error: Failed to write JSON to {path}: {e}")

def filter_and_concat_csv(base_path, patch_path, out_path, patch_symbols, key_col='symbol'):
    df_base = pd.read_csv(base_path) if os.path.exists(base_path) else pd.DataFrame()
    df_patch = pd.read_csv(patch_path) if os.path.exists(patch_path) else pd.DataFrame()
    
    if len(df_base) > 0 and key_col in df_base.columns:
        df_base_filtered = df_base[~df_base[key_col].isin(patch_symbols)]
    else:
        df_base_filtered = df_base
        
    df_combined = pd.concat([df_base_filtered, df_patch], ignore_index=True)
    df_combined.to_csv(out_path, index=False)
    print(f"Saved merged CSV to {out_path} ({len(df_combined)} rows)")

def merge_jsonl_files(base_path, patch_path, out_path, patch_symbols):
    lines_written = 0
    with open(out_path, 'w', encoding='utf-8') as out_f:
        if os.path.exists(base_path):
            with open(base_path, 'r', encoding='utf-8') as base_f:
                for line in base_f:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                        sym = obj.get('symbol')
                        if sym not in patch_symbols:
                            out_f.write(line)
                            lines_written += 1
                    except Exception:
                        out_f.write(line)
                        lines_written += 1
                        
        if os.path.exists(patch_path):
            with open(patch_path, 'r', encoding='utf-8') as patch_f:
                for line in patch_f:
                    if line.strip():
                        out_f.write(line)
                        lines_written += 1
    print(f"Saved merged JSONL to {out_path} ({lines_written} lines)")

def main():
    if len(sys.argv) < 3:
        print("Usage: python3 scripts/merge_bollinger_runs.py <base_run_dir> <patch_run_dir> [output_dir]")
        sys.exit(1)
        
    base_run = os.path.abspath(sys.argv[1])
    patch_run = os.path.abspath(sys.argv[2])
    
    # 1. Determine Output Directory Name
    if len(sys.argv) >= 4:
        out_dir = os.path.abspath(sys.argv[3])
    else:
        base_parent = os.path.dirname(base_run)
        base_name = os.path.basename(base_run)
        patch_name = os.path.basename(patch_run)
        out_dir = os.path.join(base_parent, f"combined_{base_name}_plus_{patch_name}")
        
    print(f"Merging runs:\n  Base:  {base_run}\n  Patch: {patch_run}\n  Into:  {out_dir}\n")
    os.makedirs(out_dir, exist_ok=True)
    
    # 2. Extract Patch Symbols
    patch_trades_path = os.path.join(patch_run, "trades.csv")
    patch_status_path = os.path.join(patch_run, "symbol_quadrant_status.csv")
    
    patch_symbols = set()
    if os.path.exists(patch_trades_path):
        df_patch_trades = pd.read_csv(patch_trades_path)
        if len(df_patch_trades) > 0 and 'symbol' in df_patch_trades.columns:
            patch_symbols.update(df_patch_trades['symbol'].dropna().unique())
            
    if os.path.exists(patch_status_path):
        df_patch_status = pd.read_csv(patch_status_path)
        if len(df_patch_status) > 0 and 'symbol' in df_patch_status.columns:
            patch_symbols.update(df_patch_status['symbol'].dropna().unique())
            
    patch_symbols = sorted(list(patch_symbols))
    print(f"Found {len(patch_symbols)} patch symbols to replace in base: {patch_symbols}")
    
    # 3. Merge CSV files
    csv_files = ["trades.csv", "verification_status.csv", "symbol_quadrant_status.csv", "open_trades.csv"]
    for csv_file in csv_files:
        filter_and_concat_csv(
            os.path.join(base_run, csv_file),
            os.path.join(patch_run, csv_file),
            os.path.join(out_dir, csv_file),
            patch_symbols
        )
        
    # 4. Merge JSONL logs
    jsonl_files = ["raw_chart_events.jsonl", "raw_strategy_reports.jsonl"]
    for jsonl_file in jsonl_files:
        merge_jsonl_files(
            os.path.join(base_run, jsonl_file),
            os.path.join(patch_run, jsonl_file),
            os.path.join(out_dir, jsonl_file),
            patch_symbols
        )
        
    # 5. Handle run_manifest.json
    base_manifest = read_json_safe(os.path.join(base_run, "run_manifest.json"), {})
    patch_manifest = read_json_safe(os.path.join(patch_run, "run_manifest.json"), {})
    
    combined_manifest = base_manifest.copy()
    combined_manifest["runDir"] = out_dir
    combined_manifest["endedAt"] = patch_manifest.get("endedAt", combined_manifest.get("endedAt"))
    
    # Re-calculate counts from merged files
    merged_status_path = os.path.join(out_dir, "symbol_quadrant_status.csv")
    if os.path.exists(merged_status_path):
        df_status = pd.read_csv(merged_status_path)
        combined_manifest["completedCount"] = int(len(df_status))
        
    # Add merge audit log
    combined_manifest["mergedFrom"] = {
        "base_run_dir": base_run,
        "missing_rerun_dir": patch_run,
        "replacement_symbols": patch_symbols
    }
    write_json_safe(os.path.join(out_dir, "run_manifest.json"), combined_manifest)
    print("Saved run_manifest.json")
    
    # 6. Handle run_certification.json
    base_cert = read_json_safe(os.path.join(base_run, "run_certification.json"), {})
    patch_cert = read_json_safe(os.path.join(patch_run, "run_certification.json"), {})
    
    combined_cert = base_cert.copy()
    combined_cert["run_dir"] = out_dir
    
    # Determine final pass from merged verification
    merged_ver_path = os.path.join(out_dir, "verification_status.csv")
    if os.path.exists(merged_ver_path):
        df_ver = pd.read_csv(merged_ver_path)
        failed_count = len(df_ver[df_ver['certification_status'] != 'certified_closed'])
        certified_count = len(df_ver[df_ver['certification_status'] == 'certified_closed'])
        
        combined_cert["expected_symbol_count"] = int(len(df_ver))
        combined_cert["expected_quadrant_count"] = int(len(df_ver))
        combined_cert["scanned_symbol_count"] = int(len(df_ver))
        combined_cert["total_quadrant_results"] = int(len(df_ver))
        combined_cert["certified_count"] = certified_count
        combined_cert["failed_count"] = failed_count
        
        # Merge validations status (all true except eod/strict if failed)
        validations = base_cert.get("validations", {}).copy()
        patch_validations = patch_cert.get("validations", {})
        
        # If either failed EOD validation, combine results
        validations["eod_exits_verified"] = bool(validations.get("eod_exits_verified", True) and patch_validations.get("eod_exits_verified", True))
        validations["strict_run_valid"] = bool(validations.get("strict_run_valid", True) and patch_validations.get("strict_run_valid", True))
        
        combined_cert["validations"] = validations
        combined_cert["final_pass"] = "certified_complete" if (failed_count == 0 and validations.get("eod_exits_verified", True)) else "FAIL"
        
    write_json_safe(os.path.join(out_dir, "run_certification.json"), combined_cert)
    print("Saved run_certification.json")
    
    # 7. Copy plain files (watchlist_symbols.txt, scan_health.json, skipped_symbols.csv)
    plain_files = ["watchlist_symbols.txt", "scan_health.json", "skipped_symbols.csv"]
    for f_name in plain_files:
        src = os.path.join(base_run, f_name)
        dst = os.path.join(out_dir, f_name)
        if os.path.exists(src):
            try:
                import shutil
                shutil.copy2(src, dst)
            except Exception as e:
                print(f"Warning: Failed to copy {f_name}: {e}")
                
    print("\nMerge complete! Run analytics and ratios generator on the output directory next.")

if __name__ == "__main__":
    main()
