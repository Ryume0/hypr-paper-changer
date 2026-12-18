#!/usr/bin/env python3
"""Interactive TUI wallpaper switcher for hyprpaper using hyprctl."""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

_VENV_PYTHON = Path(__file__).resolve().parent / ".venv" / "bin" / "python3"
if (
    _VENV_PYTHON.is_file()
    and Path(sys.prefix).resolve() != _VENV_PYTHON.parent.parent.resolve()
):
    os.execv(str(_VENV_PYTHON), [str(_VENV_PYTHON), *sys.argv])

from dotenv import load_dotenv
from PIL import Image as PILImage
from PIL import ImageOps

if TYPE_CHECKING:
    from textual_image.widget._base import Image as BaseImageWidget

SUPPORTED_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".jxl", ".bmp", ".avif"}
)
FIT_MODES = ("cover", "contain", "fill", "tile")
THUMBNAIL_MAX_SIZE = (900, 600)
THUMBNAIL_CACHE_LIMIT = 64


@dataclass(frozen=True)
class MonitorInfo:
    name: str
    width: int | None = None
    height: int | None = None
    focused: bool = False

    @property
    def label(self) -> str:
        if self.width and self.height:
            return f"{self.name} ({self.width}×{self.height})"
        return self.name


@dataclass(frozen=True)
class WallpaperMeta:
    width: int
    height: int
    img_format: str
    size_bytes: int


def load_wallpaper_dir(env_file: Path | None = None) -> Path:
    """Load WALLPAPER_PATH from .env located next to this script (or CWD)."""
    script_env = env_file or (Path(__file__).resolve().parent / ".env")
    if script_env.is_file():
        load_dotenv(dotenv_path=script_env)
    elif not load_dotenv():
        raise FileNotFoundError(
            f".env not found (checked {script_env} and current working directory)"
        )

    raw_path = os.getenv("WALLPAPER_PATH")
    if not raw_path:
        raise ValueError("WALLPAPER_PATH is not set in .env")

    wallpaper_dir = Path(os.path.expanduser(raw_path)).resolve()
    if not wallpaper_dir.is_dir():
        raise FileNotFoundError(
            f"WALLPAPER_PATH directory does not exist: {wallpaper_dir}"
        )
    return wallpaper_dir


def discover_wallpapers(wallpaper_dir: Path) -> list[Path]:
    """Recursively find supported image files inside wallpaper_dir."""
    found: list[Path] = []
    for entry in wallpaper_dir.rglob("*"):
        if not entry.is_file():
            continue
        rel_parts = entry.relative_to(wallpaper_dir).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        if entry.suffix.lower() in SUPPORTED_EXTENSIONS:
            found.append(entry)

    found.sort(key=lambda p: str(p.relative_to(wallpaper_dir)).casefold())
    return found


def get_monitors() -> list[MonitorInfo]:
    """Query active monitors from Hyprland via `hyprctl -j monitors`."""
    try:
        result = subprocess.run(
            ["hyprctl", "-j", "monitors"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []

    if result.returncode != 0 or not result.stdout.strip():
        return []

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return []

    monitors: list[MonitorInfo] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if isinstance(name, str) and name:
                monitors.append(
                    MonitorInfo(
                        name=name,
                        width=item.get("width") if isinstance(item.get("width"), int) else None,
                        height=item.get("height") if isinstance(item.get("height"), int) else None,
                        focused=bool(item.get("focused", False)),
                    )
                )
    return monitors


def build_hyprpaper_command(
    image_path: Path, monitor: str = "", fit_mode: str = "cover"
) -> list[str]:
    """Build the hyprctl command for hyprpaper v0.8+."""
    if fit_mode not in FIT_MODES:
        raise ValueError(f"Unsupported fit_mode: {fit_mode}")
    arg = f"{monitor},{image_path.resolve()},{fit_mode}"
    return ["hyprctl", "hyprpaper", "wallpaper", arg]


def set_wallpaper(
    image_path: Path, monitor: str = "", fit_mode: str = "cover"
) -> tuple[bool, str]:
    """Apply a wallpaper in hyprpaper via hyprctl."""
    cmd = build_hyprpaper_command(image_path, monitor=monitor, fit_mode=fit_mode)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except FileNotFoundError:
        return False, "hyprctl not found in PATH"
    except subprocess.TimeoutExpired:
        return False, "hyprctl timed out"

    output = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()
    combined = "\n".join(part for part in (output, stderr) if part)
    lowered = combined.lower()

    has_error_text = any(
        token in lowered
        for token in ("error", "couldn't", "could not", "invalid", "failed", "not running")
    )
    if result.returncode != 0 or has_error_text:
        return False, combined or f"hyprctl exited with status {result.returncode}"

    return True, combined or "ok"


def format_file_size(size_bytes: int) -> str:
    """Format byte size in human-readable units."""
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size_bytes} B"


def load_thumbnail(path: Path) -> tuple[PILImage.Image, WallpaperMeta]:
    """Open an image, capture original metadata, and return a resized RGB thumbnail."""
    stat = path.stat()
    with PILImage.open(path) as img:
        img_format = (img.format or path.suffix.lstrip(".")).upper()
        transposed = ImageOps.exif_transpose(img)
        orig_width, orig_height = transposed.size
        thumb = transposed.convert("RGB")
        thumb.thumbnail(THUMBNAIL_MAX_SIZE, PILImage.Resampling.LANCZOS)

    meta = WallpaperMeta(
        width=orig_width,
        height=orig_height,
        img_format=img_format,
        size_bytes=stat.st_size,
    )
    return thumb, meta


def resolve_image_widget_class(renderer: str) -> type[BaseImageWidget]:
    """Lazily import textual_image widget class so terminal probing only runs for TUI."""
    from textual_image import widget as image_widget

    mapping = {
        "auto": image_widget.Image,
        "tgp": image_widget.TGPImage,
        "sixel": image_widget.SixelImage,
        "halfcell": image_widget.HalfcellImage,
        "unicode": image_widget.UnicodeImage,
    }
    return mapping[renderer]


def create_tui_app(
    wallpaper_dir: Path,
    *,
    initial_monitor: str = "",
    initial_fit_mode: str = "cover",
    renderer: str = "auto",
):
    """Build and return the Textual wallpaper picker App instance."""
    from textual import on, work
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Container, Horizontal, Vertical
    from textual.widgets import Button, Footer, Header, Input, Label, OptionList, Select, Static
    from textual.widgets.option_list import Option

    ImageWidget = resolve_image_widget_class(renderer)

    class WallpaperApp(App[None]):
        TITLE = "Hyprpaper Wallpaper Picker"
        SUB_TITLE = str(wallpaper_dir)

        CSS = """
        Screen {
            layout: vertical;
        }

        #main {
            height: 1fr;
        }

        #sidebar {
            width: 38%;
            min-width: 28;
            height: 1fr;
            border-right: solid $primary-background-lighten-2;
            padding: 1 1 0 1;
        }

        #filter-input {
            margin-bottom: 1;
        }

        #wallpaper-list {
            height: 1fr;
            border: solid $surface-lighten-1;
        }

        #preview-pane {
            width: 62%;
            height: 1fr;
            padding: 1 2 0 2;
        }

        #preview-box {
            height: 1fr;
            width: 1fr;
            border: round $primary;
            align: center middle;
            padding: 1;
            background: $surface-darken-1;
        }

        #preview-image {
            width: auto;
            height: auto;
        }

        #preview-status {
            width: auto;
            height: auto;
            color: $text-muted;
            text-align: center;
        }

        #meta-bar {
            height: auto;
            padding: 1 1 0 1;
            color: $text-muted;
            text-align: center;
        }

        #controls {
            height: auto;
            margin-top: 1;
            align: left middle;
        }

        .control-group {
            width: 1fr;
            height: auto;
            margin-right: 1;
        }

        .control-label {
            color: $text-muted;
            margin-bottom: 0;
        }

        #action-buttons {
            width: auto;
            height: auto;
            align: right bottom;
            padding-top: 1;
        }

        #action-buttons Button {
            margin-left: 1;
            min-width: 10;
        }

        .hidden {
            display: none;
        }
        """

        BINDINGS = [
            Binding("q", "quit", "Quit"),
            Binding("enter", "apply_selected", "Apply", show=True),
            Binding("a", "apply_selected", "Apply", show=False),
            Binding("slash", "focus_filter", "Search"),
            Binding("j", "cursor_down", "Down", show=False),
            Binding("k", "cursor_up", "Up", show=False),
            Binding("r", "random_wallpaper", "Random"),
            Binding("m", "cycle_monitor", "Monitor"),
            Binding("f", "cycle_fit_mode", "Fit"),
            Binding("R", "refresh_all", "Refresh"),
            Binding("escape", "focus_list", "List", show=False),
        ]

        def __init__(self) -> None:
            super().__init__()
            self.wallpaper_dir = wallpaper_dir
            self.all_wallpapers: list[Path] = []
            self.filtered_wallpapers: list[Path] = []
            self.monitors: list[MonitorInfo] = []
            self.selected_monitor: str = initial_monitor
            self.selected_fit_mode: str = (
                initial_fit_mode if initial_fit_mode in FIT_MODES else "cover"
            )
            self._current_preview_path: Path | None = None
            self._preview_widget: BaseImageWidget | None = None
            self._thumb_cache: OrderedDict[tuple[Path, int], tuple[PILImage.Image, WallpaperMeta]] = OrderedDict()

        def compose(self) -> ComposeResult:
            yield Header(show_clock=False)
            with Horizontal(id="main"):
                with Vertical(id="sidebar"):
                    yield Input(
                        placeholder="Filter wallpapers... (press /)",
                        id="filter-input",
                    )
                    yield OptionList(id="wallpaper-list")
                with Vertical(id="preview-pane"):
                    with Container(id="preview-box"):
                        yield ImageWidget(id="preview-image", classes="hidden")
                        yield Static("Select a wallpaper to preview", id="preview-status")
                    yield Static("", id="meta-bar")
                    with Horizontal(id="controls"):
                        with Vertical(classes="control-group"):
                            yield Label("Monitor", classes="control-label")
                            yield Select(
                                [("All monitors", "")],
                                value="",
                                allow_blank=False,
                                compact=True,
                                id="monitor-select",
                            )
                        with Vertical(classes="control-group"):
                            yield Label("Fit mode", classes="control-label")
                            yield Select(
                                [(mode, mode) for mode in FIT_MODES],
                                value=self.selected_fit_mode,
                                allow_blank=False,
                                compact=True,
                                id="fit-select",
                            )
                        with Horizontal(id="action-buttons"):
                            yield Button("Apply", variant="primary", id="apply-btn")
                            yield Button("Random", variant="default", id="random-btn")
            yield Footer()

        def on_mount(self) -> None:
            self._preview_widget = self.query_one("#preview-image", ImageWidget)
            self._reload_monitors()
            self._reload_wallpapers()
            self.query_one("#wallpaper-list", OptionList).focus()

        def on_unmount(self) -> None:
            if (
                self._preview_widget is not None
                and self._preview_widget._renderable is not None
            ):
                self._preview_widget._renderable.cleanup()
                self._preview_widget._renderable = None

        def _reload_monitors(self) -> None:
            self.monitors = get_monitors()
            options: list[tuple[str, str]] = [("All monitors", "")]
            known_values = {""}
            for mon in self.monitors:
                options.append((mon.label, mon.name))
                known_values.add(mon.name)

            if self.selected_monitor not in known_values:
                if self.selected_monitor:
                    options.append((self.selected_monitor, self.selected_monitor))
                else:
                    self.selected_monitor = ""

            monitor_select = self.query_one("#monitor-select", Select)
            monitor_select.set_options(options)
            monitor_select.value = self.selected_monitor

        def _reload_wallpapers(self) -> None:
            self.all_wallpapers = discover_wallpapers(self.wallpaper_dir)
            query = self.query_one("#filter-input", Input).value
            self._apply_filter(query)

        def _apply_filter(self, query: str) -> None:
            needle = query.strip().casefold()
            if needle:
                self.filtered_wallpapers = [
                    p
                    for p in self.all_wallpapers
                    if needle in str(p.relative_to(self.wallpaper_dir)).casefold()
                ]
            else:
                self.filtered_wallpapers = list(self.all_wallpapers)

            option_list = self.query_one("#wallpaper-list", OptionList)
            options = [
                Option(str(p.relative_to(self.wallpaper_dir)), id=str(i))
                for i, p in enumerate(self.filtered_wallpapers)
            ]
            option_list.set_options(options)

            total = len(self.all_wallpapers)
            shown = len(self.filtered_wallpapers)
            self.sub_title = (
                f"{shown}/{total} wallpapers • {self.wallpaper_dir}"
                if needle
                else f"{total} wallpapers • {self.wallpaper_dir}"
            )

            if self.filtered_wallpapers:
                option_list.highlighted = 0
                self._request_preview(self.filtered_wallpapers[0])
            else:
                self._clear_preview(
                    "No wallpapers match your filter"
                    if total
                    else f"No supported images found in {self.wallpaper_dir}"
                )

        def _get_highlighted_wallpaper(self) -> Path | None:
            option_list = self.query_one("#wallpaper-list", OptionList)
            idx = option_list.highlighted
            if idx is None or not (0 <= idx < len(self.filtered_wallpapers)):
                return None
            return self.filtered_wallpapers[idx]

        def _clear_preview(self, message: str) -> None:
            self._current_preview_path = None
            img_widget = self.query_one("#preview-image", ImageWidget)
            status = self.query_one("#preview-status", Static)
            meta_bar = self.query_one("#meta-bar", Static)
            img_widget.image = None
            img_widget.add_class("hidden")
            status.update(message)
            status.remove_class("hidden")
            meta_bar.update("")

        def _request_preview(self, path: Path) -> None:
            self._current_preview_path = path
            try:
                mtime_ns = path.stat().st_mtime_ns
            except OSError as exc:
                self._show_preview_error(path, str(exc))
                return

            cache_key = (path, mtime_ns)
            cached = self._thumb_cache.get(cache_key)
            if cached is not None:
                self._thumb_cache.move_to_end(cache_key)
                thumb, meta = cached
                self._display_preview(path, thumb, meta)
                return

            self._load_preview_worker(path, mtime_ns)

        @work(exclusive=True, thread=True)
        def _load_preview_worker(self, path: Path, mtime_ns: int) -> None:
            try:
                thumb, meta = load_thumbnail(path)
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(self._show_preview_error, path, str(exc))
                return

            self.call_from_thread(
                self._on_preview_loaded, path, mtime_ns, thumb, meta
            )

        def _on_preview_loaded(
            self,
            path: Path,
            mtime_ns: int,
            thumb: PILImage.Image,
            meta: WallpaperMeta,
        ) -> None:
            cache_key = (path, mtime_ns)
            self._thumb_cache[cache_key] = (thumb, meta)
            self._thumb_cache.move_to_end(cache_key)
            while len(self._thumb_cache) > THUMBNAIL_CACHE_LIMIT:
                self._thumb_cache.popitem(last=False)

            if self._current_preview_path == path:
                self._display_preview(path, thumb, meta)

        def _display_preview(
            self, path: Path, thumb: PILImage.Image, meta: WallpaperMeta
        ) -> None:
            img_widget = self.query_one("#preview-image", ImageWidget)
            status = self.query_one("#preview-status", Static)
            meta_bar = self.query_one("#meta-bar", Static)

            status.add_class("hidden")
            img_widget.remove_class("hidden")
            img_widget.image = thumb

            rel_name = path.relative_to(self.wallpaper_dir)
            meta_bar.update(
                f"{rel_name}  •  {meta.width}×{meta.height}  •  "
                f"{meta.img_format}  •  {format_file_size(meta.size_bytes)}"
            )

        def _show_preview_error(self, path: Path, error: str) -> None:
            if self._current_preview_path != path:
                return
            img_widget = self.query_one("#preview-image", ImageWidget)
            status = self.query_one("#preview-status", Static)
            meta_bar = self.query_one("#meta-bar", Static)

            img_widget.image = None
            img_widget.add_class("hidden")
            status.update(f"Preview unavailable:\n{error}")
            status.remove_class("hidden")
            meta_bar.update(str(path.relative_to(self.wallpaper_dir)))

        def _apply_wallpaper(self, path: Path) -> None:
            self._apply_wallpaper_worker(
                path, self.selected_monitor, self.selected_fit_mode
            )

        @work(exclusive=True, thread=True)
        def _apply_wallpaper_worker(
            self, path: Path, monitor: str, fit_mode: str
        ) -> None:
            ok, msg = set_wallpaper(path, monitor=monitor, fit_mode=fit_mode)
            self.call_from_thread(self._on_wallpaper_applied, path, monitor, fit_mode, ok, msg)

        def _on_wallpaper_applied(
            self, path: Path, monitor: str, fit_mode: str, ok: bool, msg: str
        ) -> None:
            target = monitor or "all monitors"
            rel_name = path.relative_to(self.wallpaper_dir)
            if ok:
                self.notify(
                    f"Applied {rel_name} → {target} ({fit_mode})",
                    title="Wallpaper updated",
                    severity="information",
                )
            else:
                self.notify(
                    msg,
                    title="hyprctl failed",
                    severity="error",
                    timeout=6,
                )

        @on(Input.Changed, "#filter-input")
        def _on_filter_changed(self, event: Input.Changed) -> None:
            self._apply_filter(event.value)

        @on(Input.Submitted, "#filter-input")
        def _on_filter_submitted(self) -> None:
            self.query_one("#wallpaper-list", OptionList).focus()

        def on_key(self, event) -> None:
            if (
                event.key == "down"
                and self.focused is not None
                and self.focused.id == "filter-input"
            ):
                self.query_one("#wallpaper-list", OptionList).focus()
                event.stop()

        @on(OptionList.OptionHighlighted, "#wallpaper-list")
        def _on_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
            idx = event.option_index
            if 0 <= idx < len(self.filtered_wallpapers):
                self._request_preview(self.filtered_wallpapers[idx])

        @on(OptionList.OptionSelected, "#wallpaper-list")
        def _on_option_selected(self, event: OptionList.OptionSelected) -> None:
            idx = event.option_index
            if 0 <= idx < len(self.filtered_wallpapers):
                self._apply_wallpaper(self.filtered_wallpapers[idx])

        @on(Select.Changed, "#monitor-select")
        def _on_monitor_changed(self, event: Select.Changed) -> None:
            if isinstance(event.value, str):
                self.selected_monitor = event.value

        @on(Select.Changed, "#fit-select")
        def _on_fit_changed(self, event: Select.Changed) -> None:
            if isinstance(event.value, str) and event.value in FIT_MODES:
                self.selected_fit_mode = event.value

        @on(Button.Pressed, "#apply-btn")
        def _on_apply_pressed(self) -> None:
            self.action_apply_selected()

        @on(Button.Pressed, "#random-btn")
        def _on_random_pressed(self) -> None:
            self.action_random_wallpaper()

        def action_apply_selected(self) -> None:
            selected = self._get_highlighted_wallpaper()
            if selected is None:
                self.notify("No wallpaper selected", severity="warning")
                return
            self._apply_wallpaper(selected)

        def action_focus_filter(self) -> None:
            self.query_one("#filter-input", Input).focus()

        def action_focus_list(self) -> None:
            self.query_one("#wallpaper-list", OptionList).focus()

        def action_cursor_down(self) -> None:
            self.query_one("#wallpaper-list", OptionList).action_cursor_down()

        def action_cursor_up(self) -> None:
            self.query_one("#wallpaper-list", OptionList).action_cursor_up()

        def action_random_wallpaper(self) -> None:
            if not self.filtered_wallpapers:
                self.notify("No wallpapers available", severity="warning")
                return
            option_list = self.query_one("#wallpaper-list", OptionList)
            current_idx = option_list.highlighted
            candidates = list(range(len(self.filtered_wallpapers)))
            if len(candidates) > 1 and current_idx in candidates:
                candidates.remove(current_idx)
            chosen_idx = random.choice(candidates)
            option_list.highlighted = chosen_idx
            chosen_path = self.filtered_wallpapers[chosen_idx]
            self._request_preview(chosen_path)
            self._apply_wallpaper(chosen_path)

        def action_cycle_monitor(self) -> None:
            values = [""] + [m.name for m in self.monitors]
            if not values:
                return
            try:
                next_idx = (values.index(self.selected_monitor) + 1) % len(values)
            except ValueError:
                next_idx = 0
            self.selected_monitor = values[next_idx]
            self.query_one("#monitor-select", Select).value = self.selected_monitor

        def action_cycle_fit_mode(self) -> None:
            try:
                next_idx = (FIT_MODES.index(self.selected_fit_mode) + 1) % len(FIT_MODES)
            except ValueError:
                next_idx = 0
            self.selected_fit_mode = FIT_MODES[next_idx]
            self.query_one("#fit-select", Select).value = self.selected_fit_mode

        def action_refresh_all(self) -> None:
            self._thumb_cache.clear()
            self._reload_monitors()
            self._reload_wallpapers()
            self.notify("Refreshed wallpapers and monitors", severity="information")

    return WallpaperApp()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TUI wallpaper switcher for hyprpaper using hyprctl."
    )
    parser.add_argument(
        "-l",
        "--list",
        action="store_true",
        help="List all wallpapers found in WALLPAPER_PATH and exit.",
    )
    parser.add_argument(
        "-r",
        "--random",
        action="store_true",
        help="Set a random wallpaper immediately and exit.",
    )
    parser.add_argument(
        "-s",
        "--set",
        metavar="WALLPAPER",
        help="Set a specific wallpaper (relative to WALLPAPER_PATH or absolute path) and exit.",
    )
    parser.add_argument(
        "-m",
        "--monitor",
        default="",
        help="Target monitor name (default: all monitors).",
    )
    parser.add_argument(
        "-f",
        "--fit",
        choices=FIT_MODES,
        default="cover",
        help="Fit mode for hyprpaper (default: cover).",
    )
    parser.add_argument(
        "--renderer",
        choices=("auto", "tgp", "sixel", "halfcell", "unicode"),
        default="auto",
        help="Terminal image preview renderer (default: auto).",
    )
    return parser


def resolve_wallpaper_arg(wallpaper_arg: str, wallpaper_dir: Path) -> Path:
    """Resolve a user-supplied wallpaper path (absolute or relative to WALLPAPER_PATH)."""
    candidate = Path(os.path.expanduser(wallpaper_arg))
    if candidate.is_file():
        return candidate.resolve()
    rel_candidate = wallpaper_dir / wallpaper_arg
    if rel_candidate.is_file():
        return rel_candidate.resolve()
    raise FileNotFoundError(f"Wallpaper not found: {wallpaper_arg}")


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        wallpaper_dir = load_wallpaper_dir()
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.list:
        wallpapers = discover_wallpapers(wallpaper_dir)
        for wp in wallpapers:
            print(wp.relative_to(wallpaper_dir))
        return 0

    if args.set:
        try:
            target = resolve_wallpaper_arg(args.set, wallpaper_dir)
        except FileNotFoundError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        ok, msg = set_wallpaper(target, monitor=args.monitor, fit_mode=args.fit)
        if not ok:
            print(f"Error: {msg}", file=sys.stderr)
            return 1
        print(f"Applied {target.name} ({args.monitor or 'all monitors'}, {args.fit})")
        return 0

    if args.random:
        wallpapers = discover_wallpapers(wallpaper_dir)
        if not wallpapers:
            print(f"Error: no wallpapers found in {wallpaper_dir}", file=sys.stderr)
            return 1
        chosen = random.choice(wallpapers)
        ok, msg = set_wallpaper(chosen, monitor=args.monitor, fit_mode=args.fit)
        if not ok:
            print(f"Error: {msg}", file=sys.stderr)
            return 1
        print(
            f"Applied {chosen.relative_to(wallpaper_dir)} "
            f"({args.monitor or 'all monitors'}, {args.fit})"
        )
        return 0

    app = create_tui_app(
        wallpaper_dir,
        initial_monitor=args.monitor,
        initial_fit_mode=args.fit,
        renderer=args.renderer,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
