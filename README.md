# hypr-paper-changer

> **⚠️ DISCLAIMER: FULLY VIBECODED — ABSOLUTELY NO GUARANTEE**
>
> This entire project is 100% vibecoded. There is **ABSOLUTELY NO GUARANTEE, NO WARRANTY, AND NO SUPPORT** of any kind. It works on my machine™ — if it breaks your setup, eats your wallpapers, or melts your Hyprland config, that's on you. Use entirely at your own risk.

A small terminal UI (TUI) wallpaper picker for `hyprpaper` (v0.8+) using `hyprctl`, with live image previews right in your terminal (Kitty Graphics Protocol with automatic Sixel / half-cell fallback).

## Setup

1. Create a `.env` file in the repo root pointing to your wallpaper folder:
   ```env
   WALLPAPER_PATH='/path/to/your/wallpapers'
   ```
2. Create a virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Run it:
   ```bash
   ./wallpaper.py
   ```
   *(Optional)* Symlink it into `~/.local/bin` to run `wallpaper` from anywhere:
   ```bash
   mkdir -p ~/.local/bin
   ln -sf "$PWD/wallpaper.py" ~/.local/bin/wallpaper
   ```

## Controls

- `↑` / `↓` or `j` / `k` — browse wallpapers
- `/` — filter by filename/path
- `Enter` — apply selected wallpaper via `hyprctl`
- `r` — apply a random wallpaper
- `m` — cycle monitor (`All monitors` or detected outputs)
- `f` — cycle fit mode (`cover`, `contain`, `fill`, `tile`)
- `R` — refresh list & monitors
- `q` — quit

## CLI Options

```bash
./wallpaper.py --list
./wallpaper.py --random
./wallpaper.py --set subfolder/image.jpg --monitor DP-1 --fit cover
```
