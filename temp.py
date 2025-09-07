# candlestick_charts_generator.py
# Requires: pandas, yfinance, mplfinance, os, shutil, sys, subprocess, math

import pandas as pd
import yfinance as yf
import mplfinance as mpf
import os
import shutil
import sys
import subprocess
import math
from typing import List

def prompt_country():
    while True:
        country = input("Select country ('US' or 'India'): ").strip()
        if country.lower() in ("us", "india"):
            return country.upper()
        print("Invalid input. Please enter 'US' or 'India'.")

def prompt_period_interval():
    period = input("Enter chart period (e.g., '6mo', '1y'): ").strip()
    interval = input("Enter chart interval (e.g., '1d', '1wk'): ").strip()
    return period, interval

def prompt_top_n():
    while True:
        n = input("Enter integer number of stocks to process from top of CSV: ").strip()
        try:
            n_int = int(n)
            if n_int > 0:
                return n_int
            else:
                print("Please enter a positive integer.")
        except:
            print("Invalid integer. Try again.")

def read_tickers_from_csv(path: str, top_n: int) -> List[str]:
    df = pd.read_csv(path, header=0, dtype=str)
    if df.shape[1] < 1:
        raise ValueError(f"CSV '{path}' does not contain any columns.")
    # Use first column as ticker column (preserve order)
    tickers = df.iloc[:, 0].astype(str).str.strip().tolist()
    # preserve top_n order
    return tickers[:top_n]

def ensure_clean_folder(main_folder: str, subfolder_name: str) -> str:
    if not os.path.exists(main_folder):
        os.makedirs(main_folder, exist_ok=True)
    full_path = os.path.join(main_folder, subfolder_name)
    # If exists, delete entirely then recreate
    if os.path.exists(full_path):
        print(f"Folder '{full_path}' already exists — deleting for a clean run...")
        shutil.rmtree(full_path)
    os.makedirs(full_path, exist_ok=True)
    return full_path

def chunk_list(lst: List[str], chunk_size: int):
    for i in range(0, len(lst), chunk_size):
        yield lst[i:i+chunk_size]

def download_in_batches(tickers: List[str], period: str="max", interval: str="1d", batch_size: int=200):
    """
    Download tickers in batches to avoid API issues. Returns a pandas DataFrame possibly with MultiIndex columns.
    """
    if not tickers:
        return pd.DataFrame()
    all_batches = []
    total = len(tickers)
    for i, batch in enumerate(chunk_list(tickers, batch_size), start=1):
        print(f"Downloading batch {i} ({len(batch)} tickers) ...")
        # yfinance download; group_by='ticker' is more convenient for extraction
        try:
            batch_df = yf.download(
                tickers=" ".join(batch),
                period=period,
                interval=interval,
                group_by='ticker',
                threads=True,
                auto_adjust=False,
                prepost=False,
                progress=False
            )
        except Exception as e:
            print(f"Warning: batch download failed with error: {e}. Attempting per-ticker fallback.")
            # Fallback: download one by one and concat
            parts = []
            for t in batch:
                try:
                    single = yf.download(t, period=period, interval=interval, group_by='ticker',
                                         threads=False, auto_adjust=False, progress=False)
                    # single returns DataFrame with single ticker columns or MultiIndex, but we keep consistent
                    # Add ticker-level wrapper if needed
                    if isinstance(single.columns, pd.MultiIndex):
                        parts.append(single)
                    else:
                        # turn into columns with level0 as attribute and level1 as ticker
                        single.columns = pd.MultiIndex.from_product([single.columns, [t]])
                        parts.append(single)
                except Exception as e2:
                    print(f"  Failed to download {t}: {e2}")
            if parts:
                batch_df = pd.concat(parts, axis=1)
            else:
                batch_df = pd.DataFrame()
        all_batches.append(batch_df)
    if not all_batches:
        return pd.DataFrame()
    # Concatenate along columns (time index should align)
    try:
        combined = pd.concat(all_batches, axis=1)
    except Exception as e:
        print("Concatenation error:", e)
        # try a more robust concat by aligning on index and columns
        combined = pd.concat(all_batches, axis=1, join="outer", sort=False)
    return combined

def extract_ticker_df(all_data: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """
    Attempts robust extraction of a single ticker's OHLCV dataframe from multi-ticker download result.
    Returns DataFrame with columns ['Open','High','Low','Close','Adj Close','Volume'] if possible,
    or empty DataFrame on failure.
    """
    if all_data is None or all_data.empty:
        return pd.DataFrame()
    # If MultiIndex columns
    try:
        if isinstance(all_data.columns, pd.MultiIndex):
            # two common shapes:
            # 1) first level = ['Open','High',...], second level = ticker symbols
            #    -> use xs to get level=1 slice
            if ticker in all_data.columns.get_level_values(1):
                try:
                    df = all_data.xs(ticker, axis=1, level=1).copy()
                    # ensure typical column names
                    return df
                except Exception:
                    pass
            # 2) first level = ticker symbols, second level = ['Open','High',...']
            if ticker in all_data.columns.get_level_values(0):
                try:
                    df = all_data[ticker].copy()
                    return df
                except Exception:
                    pass
            # fallback: try selecting columns whose second level equals ticker
            matches = [col for col in all_data.columns if col[1] == ticker]
            if matches:
                df = all_data.loc[:, matches]
                # normalize columns to single-level (the attribute names)
                df.columns = [c[0] for c in df.columns]
                return df
            return pd.DataFrame()
        else:
            # Single ticker download may have simple columns
            # Heuristic: if DataFrame has columns like 'Open','High' etc, return it
            cols = [c.lower() for c in all_data.columns]
            if any(x in cols for x in ('open','high','low','close')):
                return all_data.copy()
            # otherwise empty
            return pd.DataFrame()
    except Exception as e:
        print(f"Error extracting data for {ticker}: {e}")
        return pd.DataFrame()

def safe_last_close(df: pd.DataFrame):
    if df is None or df.empty or 'Close' not in df.columns:
        return None
    s = df['Close'].dropna()
    if s.empty:
        return None
    return s.iloc[-1]

def format_pct(pct):
    try:
        if pct is None or (isinstance(pct, float) and not math.isfinite(pct)):
            return "N/A"
        return f"{pct:.2f}%"
    except:
        return "N/A"

def main():
    # Section 1 & 2: prompts and CSV selection
    country = prompt_country()
    period_input, interval_input = prompt_period_interval()
    top_n = prompt_top_n()

    if country == "US":
        csv_path = os.path.join("csv", "us.csv")
        suffix = ""
    else:
        csv_path = os.path.join("csv", "india.csv")
        suffix = ".NS"

    if not os.path.exists(csv_path):
        print(f"CSV file not found at '{csv_path}'. Exiting.")
        sys.exit(1)

    # Read tickers in original CSV order and take top_n
    try:
        raw_tickers = read_tickers_from_csv(csv_path, top_n)
    except Exception as e:
        print(f"Failed to read CSV: {e}")
        sys.exit(1)

    # Construct tickers with suffix when needed, preserving order exactly
    tickers_with_suffix = [t + suffix for t in raw_tickers]

    print(f"Processing {len(tickers_with_suffix)} tickers (in CSV order) from {csv_path} ...")

    # Section 3: Directory management
    main_out = "candlestick_charts"
    subfolder_name = f"graph_period{period_input}_interval{interval_input}"
    out_folder = ensure_clean_folder(main_out, subfolder_name)
    print(f"Output folder prepared: {out_folder}")

    # Section 4: Initial full-history download (period='max', interval='1d')
    print("Starting initial (full-history) download for calculations (period='max', interval='1d') ...")
    full_history = download_in_batches(tickers_with_suffix, period="max", interval="1d", batch_size=200)
    print("Initial download complete.")

    # Section 5: Calculations (No Sorting). results list must preserve order.
    results = []
    for t_with in tickers_with_suffix:
        # Extract ticker dataframe from full_history
        df_t = extract_ticker_df(full_history, t_with)
        if df_t is None or df_t.empty or 'Close' not in df_t.columns:
            print(f"Warning: No full-history 'Close' data for {t_with}. Skipping calculation but preserving order with N/A.")
            results.append({"ticker": t_with, "pct_from_ath": None})
            continue
        ath = None
        try:
            ath = df_t['Close'].max()
            current = safe_last_close(df_t)
            if ath is None or current is None or not math.isfinite(ath) or ath == 0:
                pct = None
            else:
                pct = (ath - current) / ath * 100.0
        except Exception as e:
            print(f"Error calculating ATH/current for {t_with}: {e}")
            pct = None
        results.append({"ticker": t_with, "pct_from_ath": pct})

    print("Calculations complete. Results list preserves input CSV order (no sorting).")

    # Section 4 continued: second download for plotting (user-specified period & interval)
    print(f"Starting second download for plotting (period='{period_input}', interval='{interval_input}') ...")
    plot_history = download_in_batches(tickers_with_suffix, period=period_input, interval=interval_input, batch_size=200)
    print("Second download complete.")

    # Section 6: Plotting logic
    binance_dark = {
        "base_mpl_style": "dark_background",
        "marketcolors": {
            "candle": {"up": "#3dc985", "down": "#ef4f60"},
            "edge": {"up": "#3dc985", "down": "#ef4f60"},
            "wick": {"up": "#3dc985", "down": "#ef4f60"},
            "ohlc": {"up": "green", "down": "red"},
            "volume": {"up": "#247252", "down": "#82333f"},
            "vcedge": {"up": "green", "down": "red"},
            "vcdopcod": False,
            "alpha": 1,
        },
        "mavcolors": ("#ad7739", "#a63ab2", "#62b8ba"),
        "facecolor": "#1b1f24",
        "gridcolor": "#2c2e31",
        "gridstyle": "--",
        "y_on_right": True,
        "rc": {
            "axes.grid": True,
            "axes.grid.axis": "y",
            "axes.edgecolor": "#474d56",
            "axes.titlecolor": "red",
            "figure.facecolor": "#161a1e",
            "figure.titlesize": 10,
            "figure.titleweight": "semibold",
            "axes.labelsize": 5,
            "axes.titlesize": 8,
            "xtick.labelsize": 5,
            "ytick.labelsize": 5,
        },
        "base_mpf_style": "binance-dark",
    }

    saved_count = 0
    for i, entry in enumerate(results, start=1):
        ticker = entry.get("ticker")
        pct = entry.get("pct_from_ath")
        pct_text = format_pct(pct)

        # Extract chart dataframe for this ticker from plot_history
        df_plot = extract_ticker_df(plot_history, ticker)
        if df_plot is None or df_plot.empty or 'Close' not in df_plot.columns:
            print(f"Skipping {ticker} for plotting (no plot data).")
            continue

        # Some tickers contain suffix '.NS' - remove for filename
        ticker_no_suffix = ticker.replace(".NS", "")

        title = f"{ticker} (Pct from ATH: {pct_text})"
        filename = f"graph{i}_{ticker_no_suffix}.png"
        save_path = os.path.join(out_folder, filename)

        # Ensure df_plot has proper columns expected by mplfinance: Open, High, Low, Close, Volume
        # If Adj Close exists but Close missing, try to recover (spec required to use Close for ATH, plotting uses Close too)
        # Also ensure the DataFrame is indexed by datetime
        try:
            # Convert index to datetime if not already
            if not isinstance(df_plot.index, pd.DatetimeIndex):
                df_plot.index = pd.to_datetime(df_plot.index)

            # Rename columns if necessary (some downloads give 'Adj Close' etc.)
            expected_cols = ['Open', 'High', 'Low', 'Close', 'Volume']
            # If columns are lowercased, normalize
            cols_lc = [c.lower() for c in df_plot.columns]
            # If exact expected names are present, proceed
            if not all(c in df_plot.columns for c in expected_cols):
                # try to map common variants
                mapping = {}
                for c in df_plot.columns:
                    c_l = c.lower()
                    if c_l == 'open':
                        mapping[c] = 'Open'
                    elif c_l == 'high':
                        mapping[c] = 'High'
                    elif c_l == 'low':
                        mapping[c] = 'Low'
                    elif c_l in ('close', 'adj close', 'adjclose', 'adjusted close'):
                        mapping[c] = 'Close'
                    elif c_l == 'volume':
                        mapping[c] = 'Volume'
                if mapping:
                    df_plot = df_plot.rename(columns=mapping)
            # Final check
            if 'Close' not in df_plot.columns or 'Open' not in df_plot.columns or 'High' not in df_plot.columns or 'Low' not in df_plot.columns:
                print(f"Skipping {ticker} for plotting (missing OHLC columns after normalization).")
                continue

            # Drop rows with NaN in Close
            df_plot = df_plot.dropna(subset=['Close'])
            if df_plot.empty:
                print(f"Skipping {ticker} for plotting (plot df empty after dropping NaNs).")
                continue

            # Prepare mplfinance plot kwargs
            save_kwargs = dict(fname=save_path, dpi=300, bbox_inches='tight')
            mpf.plot(
                df_plot,
                type='candle',
                style=binance_dark,
                title=title,
                savefig=save_kwargs,
                figratio=(20, 9),
                figscale=0.8,
                volume=True
            )
            print(f"Saved chart: {save_path}")
            saved_count += 1
        except Exception as e:
            print(f"Failed plotting/saving for {ticker}: {e}")
            continue

    # Section 7: Finalization
    print(f"Saved {saved_count} candlestick charts to '{out_folder}'")

    # Attempt to open the output folder depending on OS
    try:
        abs_path = os.path.abspath(out_folder)
        if sys.platform.startswith('win'):
            print("Opening folder in Explorer...")
            os.startfile(abs_path)
        elif sys.platform == 'darwin':
            print("Opening folder in Finder...")
            subprocess.run(['open', abs_path])
        else:
            # Assume Linux/Unix
            print("Opening folder in system file manager (xdg-open)...")
            subprocess.run(['xdg-open', abs_path])
    except Exception as e:
        print(f"Could not open folder automatically: {e}")

if __name__ == "__main__":
    main()
