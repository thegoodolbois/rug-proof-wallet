# 🛡 Rug Proof Wallet

A small desktop app that watches **your own Solana wallet**. The moment you buy a coin, it runs on-chain checks on it,
and if the checks call it a rug it **sells it right away** (99% or 100%, your choice), wherever the price is.

- A standalone desktop app with its own window (Python + Tkinter). There's no browser and no Edge/WebView engine inside.
- Runs on your computer. The review models run locally with [Ollama](https://ollama.com).
- Your private key is encrypted with your passphrase and never leaves your machine.
- **It never buys anything.** It only sells coins you bought, and only when the checks say so.

> ⚠️ Use at your own risk. This is not financial advice, and no check catches every rug. A ditch can also sell a coin
> that would have pumped. Start with a small wallet.

---

## How it decides

1. **A buy is seen.** Every few seconds it reads your wallet. A new coin, or more of one you already hold, counts as a buy.
2. **Tool check (seconds).** These are plain on-chain facts. Any of these **ditches right away**:
   - the coin's dev is on **your blocklist**;
   - one wallet holds **10%+** of the supply and flips its coins fast (a wallet that holds its coins for days is allowed);
   - the dev still holds a big bag (over 5%);
   - **bundles**: 44%+ of the supply was bought in the launch block;
   - blocklisted devs, or wallets you flagged, are among the top holders;
   - **3+ top holders carry small bags of coins made by rug devs**, with fair-play rules:
     - holders under **0.6%** of the supply can't dump the chart, so they're marked "sus" but never counted;
     - a rug-dev coin only counts if it really died (**market cap under $5k**);
     - a holder that also holds **at least $100 of a coin worth $100k+ market cap** is never flagged (stablecoins and SOL don't count; the $100 is changeable in the rules window);
     - every ditch report shows the holder's SOL profit or loss on each rug coin they hold (needs a Helius key);
     - a holder that **lost SOL** on the rug coin was a victim, not the rugger (this one needs a Helius key);
     - a top holder with **0.4%+ of the supply who MADE SOL on a rug coin** is a likely rugger - the coin is ditched (needs a Helius key; the 0.4% is changeable);
     - launchpad pools and other program vaults (addresses no person holds a key to) are never counted as holders;
   - self-owned token accounts hiding a big part of the supply.
3. **Model review (minutes).** If the tool check passes, three reviewer "seats" (holders, rug history, money flow) vote
   BUY or SKIP. Each seat asks two small local models that check each other.
   - It ditches **only if** the review says SKIP **and** the facts contain a real ⚠ warning.
   - A coin with no red flag is kept, whatever the models feel.

Every finished model review opens its own report window, whether the coin was ditched or kept. Each window reopens
at the size and place you last left it.

Two special cases:
- **Dust is ignored.** A coin worth under about $1 is never checked or sold. That covers swap routers leaving crumbs
  of the coins they route through, and airdrop spam.
- **USDC is never reviewed or ditched.** Any USDC that lands in the wallet is swapped to SOL right away, all of it.

You'll never be ditched on:
- coins **you created** from this wallet;
- coins on your **Never ditch** list;
- coins you **buy back** after a ditch (that's your call).

Every ditch opens a **full report**:
- what was sold and the transaction;
- the reason;
- every linked wallet and the rug-dev coins it holds, with **Copy** and **GMGN ↗** buttons;
- switches to whitelist a dev, mark a coin "not a scam coin", trust or flag a wallet, or never ditch the coin.
- coins made by a whitelisted dev still get the tool check, but skip the model review and are kept.

**⏭ Skip all reviews** stops every check that's running. Nothing is sold.

---

## Install

You need about **3 GB free disk** and **4 GB+ RAM** (the two models are small).

### Windows
1. Download this repository (green **Code** button → **Download ZIP**) and unzip it.
2. Double-click **`install_windows.bat`**. It:
   - installs Python 3.12 and Ollama with `winget` if they're missing;
   - makes the app's own Python environment;
   - downloads the two review models, `gemma3:1b` and `qwen2.5-coder:1.5b` (about 2 GB, once).
3. Double-click **`run_windows.bat`**.
4. Optional, for a single **`RugProofWallet.exe`** you can pin or share: double-click **`build_windows_exe.bat`**. The exe
   appears in `dist\`, needs no Python, and keeps its data in a `data` folder next to it. Ollama is still needed for the
   model review.

### macOS / Linux
```bash
git clone <this repo> rug-proof-wallet && cd rug-proof-wallet
chmod +x install_mac_linux.sh && ./install_mac_linux.sh
./run.sh
```
On macOS, install Ollama from https://ollama.com/download first. Tkinter comes from `brew install python-tk`; on
Debian/Ubuntu it's `sudo apt install python3-tk`.

### Manual install (any OS)
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip
ollama pull gemma3:1b && ollama pull qwen2.5-coder:1.5b
.venv/bin/python -m rugproof
```

---

## 🔎 Check a coin before you buy it

You don't have to buy a coin to find out what the app thinks of it. Open the **Check a coin** window and paste a coin
address, or any link or message with one in it (pump.fun, DEX Screener, a Telegram post...):

- **Windows:** double-click `check_a_coin_windows.bat`, or press **🔎 Check a coin** in the main window.
- **macOS / Linux:** `./check_a_coin.sh`
- **Any OS:** `python -m rugproof --self-check`. For text output only, use `python -m rugproof --check <coin address>`.

It runs the **same checks, in the same order**, as after a real buy:
1. your blocklist and flagged wallets;
2. the tool check;
3. likely ruggers;
4. the local model review, if you tick that box.

It then tells you whether the app would **sell** the coin or **keep** it.

Nothing is bought or sold. No wallet or key is needed.

## First run

1. The app asks for the **private key of the wallet to protect**. Paste it as base58 text, or as the `[..]` number array
   your wallet app exports.
2. Choose a **passphrase**. The key is encrypted with it (scrypt + XSalsa20-Poly1305) and saved in `data/wallet.key`.
   You type the passphrase each time you start the app.
3. Coins already in the wallet are **only listed**. Press **Check coins already held** if you want them checked too.
4. Keep a little SOL in the wallet (about 0.01) for selling fees.

**Use a dedicated trading wallet, not your main savings wallet.**

## Settings: `data/config.json` (created on first run)

| key | what it does | default |
|---|---|---|
| `rpc_url` | Solana RPC | the free public one (rate limited) |
| `helius_api_key` | free key from https://helius.dev. Faster RPC, and turns on the hold-habit and "did they profit from the rug" checks | empty |
| `ollama_url` | where Ollama runs (or set `OLLAMA_HOST`) | Ollama's standard local address |
| `models` | the two review models | `gemma3:1b`, `qwen2.5-coder:1.5b` |
| `use_models` | `false` = tool check only (fast, no Ollama needed) | `true` |
| `sell_pct` | how much to sell on a ditch | `99` |
| `poll_seconds` | how often the wallet is read | `10` |
| `slippage_bps` | sell tries: normal, then wider | `[300, 1000]` |

**Rules** (window: **⚙ My rules**, file: `data/rules.json`):
- every number in the checks above;
- your **blocklist of rug devs**. It starts empty. Add devs from a report or by hand, or **Import blocklist** from a JSON
  file (`{"devWallet": "reason", ...}` or `["devWallet", ...]`);
- your whitelisted devs, not-scam coins, trusted and flagged wallets, and never-ditch coins.

The **GMGN ↗** buttons in a report open the coin page in your normal web browser. That's the only time a browser is
used.

Check one coin from the command line, without a wallet and without selling anything:
```bash
python -m rugproof --check <token mint address>
```

## What's stored where

Everything stays in the `data/` folder next to the app, which `.gitignore` keeps out of git:

| file | contents |
|---|---|
| `wallet.key` | your encrypted key |
| `config.json`, `rules.json` | your settings and rules |
| `state.json` | the coin list |
| `decisions.jsonl`, `sells.jsonl` | every check and sell |
| `reports/` | ditch reports |
| `rugproof.log` | the log |

The app talks only to:
- your Solana RPC;
- DexScreener (prices and market caps);
- Jupiter (the sell);
- Helius (only if you add a key);
- your local Ollama.

## License
MIT. See `LICENSE`.
