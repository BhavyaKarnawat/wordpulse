# Ark Curates reels and WordPulse styles

| Reel reviewed | Visible treatment | WordPulse counterpart |
| --- | --- | --- |
| [The Weeknd, Can’t Feel My Face](https://www.instagram.com/arkcurates/reel/DhDz-ARg5Id/) | Words cluster around linked stars. The sung word takes visual focus as the layout shifts. | Constellation puts the sung word above its diamond, keeps nearby labels small, and draws the incoming link on the word clock. |
| [Tame Impala, One More Hour](https://www.instagram.com/arkcurates/reel/DhBI2tjITcu/) | A sparse word treatment leaves most of a vivid desktop image visible. | Ship and Fisheye support a sparse composition. Desktop Wallpaper can follow Windows or use a local image or looping video. |
| [Charlie Puth and Selena Gomez, We Don’t Talk Anymore](https://www.instagram.com/arkcurates/reel/Dg8IzFLgQi-/) | Stacked lyric messages and a separate compact card treatment appear over wallpaper. | Dispatch alternates chat bubbles and keeps the previous message visible. Focus Card presents one lyric line on a compact panel with a line-timing rail. |
| [Post Malone and Swae Lee, Sunflower](https://www.instagram.com/arkcurates/reel/DhJAepJg2yY/) | Small diamond nodes and faint links cover the wallpaper. The active word sits above a brighter diamond and is several sizes larger than older labels. | Constellation uses the same hierarchy in WordPulse's layout. |
| [Juice WRLD, All Girls Are the Same](https://www.instagram.com/arkcurates/reel/Dg_RPMZAupa/) and [Kanye West, Ghost Town](https://www.instagram.com/arkcurates/reel/Dg6foolAiJV/) | Incoming and outgoing lyrics use opposite sides of a conversation, with different bubble emphasis. | Dispatch keeps each line on its speaker's side and reveals its words on the song clock. |
| [Dominic Fike, Babydoll](https://www.instagram.com/arkcurates/reel/DhGgQlJAMlj/) | A wide, compact rectangular lyric treatment appears beside macOS controls. The preset and motion could not be identified from the visible sample. | No confirmed match. |

The reels credit Verci for animated lyrics and Lumn for display lighting. The clips show the macOS interface and rarely name the visible preset. [Verci's official catalog](https://www.verci.xyz/#styles) identifies all thirteen, including three Mac-only additions: Native Design Money, Map, and Notifications.

## Motion review

| Style | Reference | WordPulse change |
| --- | --- | --- |
| Code | The independent [Lilt macOS demo](https://github.com/nitrimandylis/lilt#readme) at about 9–12 seconds shows incremental typing behind an upright red cursor. Verci's catalog also describes a blinking red cursor. | Block caret follows the same frame as the typed text and snaps to the new word or row on onset. |
| Branches | The Lilt demo at about 12–15 seconds shows a continuous wavy stem advancing horizontally while branches sprout toward individual lyrics. | One stable stem per lyric line, with its current section and word branch drawn from the song clock. |
| Web | The Lilt demo at about 17–18 seconds shows a fixed radial scaffold with strands extending outward from a common center. | One stationary web per line, with a separate center-to-word strand revealed for each lyric. |
| Fisheye | Verci describes a tight three-word stack under a lens. A named creator clip that isolates this transition remains unverified. | Closer spacing and shorter transitions keep the sung word crossing a fixed focal plane without lagging fast lyrics. |

The Lilt video shows that project's own renderer. Its footage establishes the shape and direction of the motion for comparison, while exact Verci durations remain unverified.

## Published Windows lineup

The [Verci Windows listing](https://appagg.com/windows/music/verci-lyrics-45429227.html?hl=en) identifies ten styles. These mappings describe the closest WordPulse behavior.

| Verci Windows | WordPulse | Treatment |
| --- | --- | --- |
| Ship | Ship | Sparse floating words and gentle 3D drift |
| Fisheye | Fisheye | Curved three-word lens stack with the sung word in focus |
| Visual | Visual | Active word framed by nearby words |
| Fisheye Visual | Fisheye Visual | Three-word lens stack with icons that recede with the neighboring words |
| Codestyle | Code | Lyric tokens wrap at word boundaries, type from the sung onset, and hold the caret at the end |
| Codestyle Visual | Code Visual | Wrapped code layout with a separate column for lyric icons |
| Branches | Branches | A wavy stem with timed branches and round lyric junctions |
| Web | Web | Stationary mesh with a new outward strand for each word |
| Constellation | Constellation | Linked stars with the current word and incoming connection emphasized |
| Native Design | Dispatch | Lyric bubbles alternate sides, with the previous message visible above |

Constellation, Branches and Web keep the sung word readable in small windows and near screen edges. When labels compete for space, the older nodes and connections remain visible while their text yields to the current lyric.

WordPulse also offers Pop, Stamp, Line, Orbit, Inkblot, Squeeze, Remold, Prism, Marquee, Cue, Journal and Focus Card.

## Reel-inspired WordPulse styles

| Reference | WordPulse treatment |
| --- | --- |
| [motionfx.ae, Stephanie](https://www.instagram.com/reel/DfKkF3YzDcQ/) | **Barrel** rolls the previous, current and upcoming words across a curved grid drawn by the overlay. |
| [Ark Curates, Am I Dreaming](https://www.instagram.com/reel/Dg8zc9-AdiO/) | **Lyric Alerts** presents the current line with a timing rail and previews the next line in a smaller card. Both cards are drawn by WordPulse. |
| [Juice WRLD, All Girls Are the Same](https://www.instagram.com/arkcurates/reel/Dg_RPMZAupa/) | **Dispatch** reveals words inside alternating chat bubbles and keeps up to two completed messages visible when there is room. |

## Other lyric apps

The publisher's public catalog determines which style names are listed here. Some apps also combine lyric effects with full-screen scenes.

| App | Publicly documented styles |
| --- | --- |
| [Stanza](https://rayhanson.tech/projects/stanza/#the-styles) | Ship, Fisheye, Visual, Fisheye Visual, Stretch, Ransom Note, Ink, Liquid, Codestyle, Codestyle Visual, Branches, Web, Constellation, Departure Board, Score, Highlighter, Receipt, Messages, Money, Notifications, Map, Calendar, Voice Memo. |
| [Cadence](https://github.com/bplyashwanth1-stack/Cadence#features) | Word animations include Comet, Neon, Glitch, Slam, Scramble, Cascade, Flip, Highlighter, Shine, Reveal, Bounce, Bloom, Typewriter, Karaoke Fill, Wave, Pop and Fade. Layouts include a 3D stack, line layouts, Constellation, Fisheye with and without icons, boxed words, pixel breakup, extruded letters and angled tape. Other kinetic effects include orbiting text, stairs, color splits, echo trails, hinged caps and 3D twists. |
| [Velour](https://getvelour.app/) | Texts, Classic, Fisheye, Constellation, Rain and Lines are named in the public demo. The site advertises 28 additional styles there. |
| [kopi](https://kopi.alh8.dev/#styles) | Messages, Fly-through, Constellation and Word Wall are shown on the Mac page. Cover Art is an optional background across styles. |
| [LockLyrics](https://4nand1.github.io/locklyrics-releases/) | The site names seven combined looks: Night Drive, Hologram, Saturn, Northern Lights, Embers, Poster and Stickers. It advertises 23 lyric styles without naming the full set. |
| [VoxelVerse](https://apps.apple.com/us/app/voxelverse-floating-lyrics/id6830120135?mt=12) | The store lists 23 styles and describes word clusters, moving grids, elastic lettering, layered lettering and traditional lyric layouts. Individual preset names are unpublished there. |

### Additional WordPulse effects

- **Departure Board** flips the active word at onset and caps the flip to the available word duration.
- **Thermal Receipt** prints words on onset and feeds the page as completed lines accumulate.
- **Waveform Card** fills a decorative waveform using the phrase clock. It needs neither beat data nor a video.

### Candidates for WordPulse

- Poster type with clipped, oversized letters plus a readable reduced-motion treatment.
- An optional contrast backing for kinetic styles on busy wallpapers, and a preview control that repeats the same phrase when comparing styles.
