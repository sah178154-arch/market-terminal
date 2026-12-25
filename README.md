# Market Terminal

**A free, old-school market terminal that runs on your own computer.** Stocks, indices, metals, oil and crypto on one black-and-amber screen, with the source and the time next to the numbers. No account, no API keys, no cloud.

![The main screen](docs/main.jpg)

## What it does
- **Live prices day and night** for stocks, gold, oil and indices, through public 24/7 futures, next to the official exchange price.
- **Order book, live trades, VWAP and volume at price**, and whale alerts above a size you choose.
- **Heatmap, movers, market mood and headlines** from eight newsrooms.
- **SEC filings:** results against last year, insider trades, and what big funds own (13F), with links to the filings.
- **Strategy tester** with fees and slippage, always compared with just holding.
- **Paper bot** with pretend money and hard loss limits. It cannot place a real order.
- **DeFi money by chain, and a PDF report reader** that runs on your computer.
- **Honest panels:** when a source is down the screen says so. It never fills a gap with made-up numbers.

| Heatmap | On a phone |
|---|---|
| ![Heatmap](docs/heatmap.jpg) | ![Phone](docs/phone.jpg) |

## Install (Windows)
1. Install [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org).
2. Download this project (green **Code** button, then **Download ZIP**) and unzip it, or run `git clone https://github.com/sah178154-arch/market-terminal`.
3. Double-click `setup.bat`. It asks before installing, about 400 MB. It asks again before two optional extras, freqtrade and docling, about 3 GB.
4. Double-click `start.bat`. The browser opens at http://localhost:8050. Close the black window to stop.

**On your phone:** double-click `start-phone.bat` and open the link it prints, on the same Wi-Fi. If Windows asks, allow private networks only. The link contains a secret key, so do not share it.

It was built and tested on Windows 11. Mac and Linux are untested.

## Commands
Type in the orange bar and press Enter. `HELP` lists them all.

`NVDA`, `BTC 4H`, `GOLD`, `ADD TSLA`, `DEL TSLA`, `TEST NVDA`, `SEC NVDA`, `13F BRK-B`, `TVL SOLANA`, `WHALE 100000`, `NEWS`, `HEAT`, `MOVE`, `MOOD`, `AI`, `PDF`, `BOT`

## The paper bot
Tab 11. It trades BTC and ETH with a pretend $10,000 at live prices, through freqtrade in dry-run mode. No keys, no real orders.
The rule: own a coin while its daily close is above its 50-day average, otherwise hold dollars.
- **Loss limits:** after losing 5% in a day it buys nothing more that day. At 25% below its highest value it sells everything and stays off.
- **Stop and sell all** closes every pretend position. **Start over** begins a new experiment and keeps the old one in `data/bot-archive`.
- It runs only while the terminal runs and the computer is awake. It continues the same experiment after a restart.
- If the source is down it buys nothing and says so. The loss limits cannot act until prices return.

The same tab shows the harder test of all four rules, and how much data has been recorded for later tests in `data/recorder.duckdb`.

## Two prices for every stock
- **96) Live 24/7** shows the future that follows the stock. It moves at night and on weekends. It is not the exchange price, so the official one stays next to it.
- **97) Official** shows the price from the stock exchange, from Yahoo Finance, for the list and the chart.
- A row in *slanted* letters has no future, so it shows the official price in both.
- Type any number you see: `25` opens row 25, `3` opens the heatmap. Each market has its own link, for example `http://localhost:8050/#NVDA-US`.

## Where the numbers come from
| Panel | Source |
|---|---|
| Coins, order book, trades | Binance, then OKX or Bybit, through ccxt |
| Official prices of stocks, indices, oil and gold; news; movers of the last session | Yahoo Finance through yfinance, up to 20 minutes late |
| Live 24/7 prices, chart, order book and trades for stocks, indices, metals and oil; live heatmap and movers; market mood | Hyperliquid 24/7 futures, public data |
| Headlines along the bottom | Newsrooms' own accounts on Bluesky (Reuters, CNBC, MarketWatch, WSJ, AP, TechCrunch, Insider, Axios) |
| Company results, insiders, 13F | SEC EDGAR through edgartools |
| DeFi | DefiLlama |
| Second check of the strategy tester | freqtrade, simulation only, on your computer |
| PDF reader | docling, on your computer; your PDF is not sent anywhere |

## What does not work yet
- **AI analysts written by AI** need Claude Code signed in on this computer, with credit or a plan. On the last test Claude answered "Credit balance is too low". Until then the desk uses fixed rules and says so.
- **TradingAgents** is not installed: it needs its own paid AI key. The analysts here are this project's own code.
- **PDF reading is slow:** a short PDF takes one to two minutes. Check key numbers against the PDF, above all for scanned pages.
- **The freqtrade check** takes up to a minute and works for coins only.
- **Order books and trades for stocks** come from a 24/7 future that follows the stock, not from the stock exchange. Its price can differ from the real share, so it has its own blue line with its own name. Smaller companies (KO, for example) have no such future, and the panel says so.
- **These books are short:** 20 prices on each side, often less than 0.1% from the price.
- **Volume at price for stocks** uses the 24/7 future when Yahoo's minute data does not add up to the official volume. Without a future it stays hidden.
- **The strategy tester** tests one market at a time, with no short selling and no taxes. Candles smaller than a day reach back 5,000 candles at most, and less for official stock prices. A short period says little.
- **The bot does not use** whale trades, order books, news or AI yet. Whales and order books are being recorded so they can be tested first.
- **Whale trades** on the screen cover the coins in your watchlist and the futures that follow its stocks, from the moment the terminal starts, on one exchange per coin.
- **Some foreign companies** have old numbers in the SEC data file. The panel warns when that happens.
- **SEC limits:** if the SEC refuses a request, you can put your own `Name email@example.com` in `data/sec-contact.txt`.

## Files
`server.py` starts everything. `market.py` is live books and trades, `stocks.py` Yahoo, `research.py` heatmap, news and DeFi,
`perps.py` the 24/7 futures, `filings.py` SEC, `history.py` stored prices, `backtest.py` the tester, `analysts.py` the desk,
`extras.py` with `tools/` freqtrade and docling, `bot.py` with `tools/PaperBot.py` the paper bot, `robust.py` the harder test, `recorder.py` the recording. The page is in `static/`.
Exact versions are pinned in `requirements.lock`, `tools/*.lock` and `package-lock.json`. Your watchlist is `data/watchlist.json`.

## Please read
- **Not financial advice.** This is a tool for looking and learning. Prices can be late or wrong.
- The data belongs to its sources, and each has its own terms. Yahoo Finance data through yfinance is meant for personal use. Check the terms before you use any of it in a business.
- This project is independent. It is not connected to any exchange, data company or terminal maker.

## Thanks
The idea and the look were inspired by [Broke Terminal](https://broketerminal.xyz) by @DefiWimar. The code here is separate.
Built on [ccxt](https://github.com/ccxt/ccxt), [yfinance](https://github.com/ranaroussi/yfinance), [edgartools](https://github.com/dgunning/edgartools), [DefiLlama](https://defillama.com), [Lightweight Charts by TradingView](https://github.com/tradingview/lightweight-charts), [Perspective](https://github.com/perspective-dev/perspective), [DuckDB](https://github.com/duckdb/duckdb), [FastAPI](https://github.com/fastapi/fastapi), and, if you install them, [freqtrade](https://github.com/freqtrade/freqtrade) (GPL-3.0) and [docling](https://github.com/docling-project/docling).

## License
MIT, see [LICENSE](LICENSE). The packages it installs keep their own licenses.
