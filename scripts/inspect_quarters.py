import pandas as pd
from datetime import datetime

trades_df = pd.read_csv('/Users/sajal/Documents/AlgoPine/data/nifty500_backtests/nifty500_combined_trades.csv')

def parse_date(date_str):
    if pd.isna(date_str) or not date_str:
        return None
    try:
        return pd.to_datetime(date_str, format="%d/%m/%Y, %H:%M:%S")
    except Exception:
        try:
            return pd.to_datetime(date_str, format="%Y-%m-%d %H:%M:%S")
        except Exception:
            return pd.to_datetime(date_str)

trades_df['parsed_entry_time'] = trades_df['Entry Time'].apply(parse_date)
trades_df['parsed_exit_time'] = trades_df['Exit Time'].apply(parse_date)

print("Parsed dates:")
print("Min Entry:", trades_df['parsed_entry_time'].min())
print("Max Entry:", trades_df['parsed_entry_time'].max())
print("Min Exit:", trades_df['parsed_exit_time'].min())
print("Max Exit:", trades_df['parsed_exit_time'].max())

# Add quarter column
trades_df['entry_quarter'] = trades_df['parsed_entry_time'].dt.to_period('Q')
trades_df['exit_quarter'] = trades_df['parsed_exit_time'].dt.to_period('Q')

print("\nTrade count by exit quarter:")
print(trades_df['exit_quarter'].value_counts().sort_index())
