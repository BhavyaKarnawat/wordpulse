"""Application settings and display configuration."""
from dataclasses import dataclass, field
from enum import Enum
from typing import List


class DisplayStyle(Enum):
    SHIP = "SHIP"                     # 3D tilted drifting perspective wall
    FISHEYE = "FISHEYE"               # Convex optical lens barrel distortion
    FISHEYE_VISUAL = "FISHEYE_VISUAL" # Fisheye lens + contextual emojis/icons
    VISUAL = "VISUAL"                 # Fluid typography + contextual emojis/icons
    POP = "POP"                       # One big word at a time, springing in
    STAMP = "STAMP"                   # Sung word slams down; earlier words stay scattered
    LINE = "LINE"                     # Whole line; highlight wipes across each word
    ORBIT = "ORBIT"                   # Line rides a 3D carousel, sung word at the front
    INKBLOT = "INKBLOT"               # Old word melts into the new one like ink
    SQUEEZE = "SQUEEZE"               # New word squeezes the old one flat
    REMOLD = "REMOLD"                 # Old word's letters rearrange into the new word
    CONSTELLATION = "CONSTELLATION"   # Words become stars joined by lines; the map pans to the sung star
    BRANCHES = "BRANCHES"             # Words grow upward like a branching plant
    WEB = "WEB"                       # Mind-map: sung word in the middle, earlier words orbit on rings
    CODE = "CODE"                     # The line types itself out like code in an editor
    CODE_VISUAL = "CODE_VISUAL"       # Code, with each word's icon as a comment
    PRISM = "PRISM"                   # Colour travels through the sung letters
    MARQUEE = "MARQUEE"               # The current word pulls the line through a horizontal strip
    CUE = "CUE"                       # A wrapped singing line with the next phrase underneath
    JOURNAL = "JOURNAL"               # A timestamped lyric column with recent lines
    DISPATCH = "DISPATCH"             # A conversation of timed lyric cards
    BARREL = "BARREL"                 # Words roll across a curved grid
    LYRIC_ALERTS = "LYRIC_ALERTS"     # Timed lyric card with a next-line alert
    DEPARTURE = "DEPARTURE"            # Split-flap word tiles
    RECEIPT = "RECEIPT"                # Printed lyric lines
    WAVEFORM = "WAVEFORM"              # Phrase timing across a waveform
    FOCUS_CARD = "FOCUS_CARD"         # One compact line card with a timing rail


class DisplayMode(Enum):
    DESKTOP_WALLPAPER = "DESKTOP_WALLPAPER"   # Lyrics live on the desktop, behind the icons
    FULLSCREEN_AMBIENT = "FULLSCREEN_AMBIENT" # Fullscreen ambient lock-screen / screensaver
    DESKTOP_OVERLAY = "DESKTOP_OVERLAY"       # Transparent floating desktop HUD


POSITIONS = ["center", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "custom"]
SLAB_SHAPES = ["sharp", "pill", "none"]
SHUFFLE_MODES = ["off", "song", "line"]
REDUCE_MOTION = ["system", "on", "off"]
AUTO_MOOD = ["off", "beats", "full"]
FULLSCREEN_BG = ["black", "wallpaper", "album"]
# each mood has a pool of styles that suit it; with Variety on, every song picks one
DEFAULT_MOOD_STYLES = {
    "NEON": ["SQUEEZE", "POP", "STAMP", "INKBLOT", "CODE_VISUAL"],
    "BRIGHT": ["POP", "LINE", "VISUAL", "ORBIT", "WEB", "PRISM"],
    "HEAVY": ["STAMP", "SQUEEZE", "SHIP", "CODE"],
    "SMOOTH": ["REMOLD", "ORBIT", "LINE", "FISHEYE", "WEB", "BRANCHES", "MARQUEE", "JOURNAL"],
    "SOFT": ["FISHEYE", "LINE", "REMOLD", "SHIP", "CONSTELLATION", "BRANCHES", "CUE"],
}
VARIETY = ["off", "subtle", "lively"]
FRAME_RATES = ["battery", "balanced", "smooth"]
FULLSCREEN_LAYOUTS = ["lyrics", "player", "split", "art"]


@dataclass
class AppSettings:
    # what and where
    display_style: DisplayStyle = DisplayStyle.SHIP
    display_mode: DisplayMode = DisplayMode.DESKTOP_WALLPAPER
    monitor: int = 0                   # index into the monitor list (0 = primary, -1 = all displays)
    position: str = "center"           # one of POSITIONS
    custom_x: float = 0.5              # 0..1 across the screen, for position == "custom"
    custom_y: float = 0.5
    font_scale: float = 1.0            # overall word size
    max_width_pct: int = 78            # widest a word may get, % of screen width
    always_on_top: bool = False
    overlay_click_through: bool = False

    # look
    auto_theme: bool = True            # colours from the album art ("Auto Sync")
    lyric_color: str = "#ffb3c7"
    highlight_color: str = "#ff2d6f"
    secondary_color: str = "#9a7480"
    font_family: str = "Segoe UI Variable Display"
    font_border: bool = True
    uppercase: bool = False
    slab_shape: str = "sharp"          # one of SLAB_SHAPES
    wall_dim: float = 0.35             # how much the wallpaper dims while words show (0..0.8)
    wall_blur: bool = False
    wallpaper_media: str = ""
    wallpaper_folder: str = ""
    wallpaper_interval_s: int = 300
    album_background: bool = False     # use blurred album art behind the words
    fullscreen_bg: str = "black"       # fullscreen + screensaver background: black, wallpaper, album
    fullscreen_layout: str = "lyrics"  # lyrics, player, split (player and lyrics), or full-bleed art
    hd_artwork: bool = True            # look up a sharp cover for the fullscreen views (iTunes search)

    # motion
    shuffle: str = "off"               # one of SHUFFLE_MODES
    shuffle_pool: List[str] = field(default_factory=lambda: [s.value for s in DisplayStyle])
    favorite_styles: List[str] = field(default_factory=list)
    motion: float = 1.0                # 0.3 (calm) .. 1.5 (lively)
    reduce_motion: str = "system"      # follow Windows, or force on/off
    battery_saver: bool = True         # drop the heavy effects on battery
    frame_rate: str = "balanced"       # battery (30 fps), balanced (60), smooth (the screen's rate)

    # mood (tempo / energy / genre)
    auto_mood: str = "full"            # off, beats (on-beat effects only), full (also style + look)
    beat_strength: float = 1.0         # 0..1.5
    mood_styles: dict = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_MOOD_STYLES.items()})
    variety: str = "subtle"            # off, subtle, lively: per-song randomness so a session doesn't repeat itself

    # behaviour
    keep_awake: bool = True
    hide_on_fullscreen: bool = True    # step aside for games / fullscreen video
    hide_when_paused_s: int = 10       # fade the lyrics out this long after pausing (0 = never)
    hotkeys_enabled: bool = True
    experimental_audio_alignment: bool = False      # Only apply well-supported audio alignment
    timing_offset_ms: int = 0          # global; per-song offsets are stored separately
    preferred_player: str = "auto"     # "auto" or part of an app id, e.g. "Spotify"
    ignore_browsers: bool = False
    check_updates: bool = False
    update_repo: str = "BhavyaKarnawat/wordpulse"   # GitHub repo whose releases are checked
    last_update_check: float = 0.0     # when we last looked (daily at most)
    welcomed: bool = False             # first-run welcome shown
    settings_version: int = 2          # bumped when a default changes for existing installs

    # runtime only (not saved)
    start_with_windows: bool = False
    mock_mode: bool = False            # Demo / test track player
    window_opacity: float = 0.95
