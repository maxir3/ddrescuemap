# ddrescuemap

A live view of [GNU ddrescue](https://www.gnu.org/software/ddrescue/)
rescues for the Linux desktop.

Start ddrescuemap while ddrescue is running. It finds the process on its
own, opens its mapfile and keeps the view up to date: how much has been
rescued, where the read errors are, what ddrescue is doing right now, how
fast it is going and how long the current pass will still take.

![ddrescuemap following a running ddrescue](docs/live-dark.png)

ddrescuemap is a new implementation inspired by
[ddrescueview](https://sourceforge.net/projects/ddrescueview) by Martin
Bittermann. It is written in Python with GTK 4 and libadwaita and needs
nothing beyond these system libraries.

## Features

- **Finds running rescues automatically.** Without arguments, ddrescuemap
  looks for `ddrescue` processes, works out their mapfile from the command
  line and opens it. If none is running, it waits and attaches as soon as
  one starts. Several rescues at once can be switched in the header bar.
- **Live updates.** The mapfile is re-read whenever ddrescue saves it. A
  "Live" badge shows that the process is still running; when it exits, the
  final state stays on screen.
- **Rate and remaining time**, calculated from the times ddrescue saved
  the mapfile, so they do not depend on how often ddrescuemap reads it.
- **Block map** of the whole input. Each cell shows the mix of statuses it
  contains, with errors dominating: a single bad sector in a large cell is
  still shown in red.
- **Zoom and inspect.** Scroll to zoom around the pointer, drag to move,
  double-click to zoom in, right-click to zoom out. The strip above the map
  shows the whole input and the zoomed range; click it to jump. Hover or
  click a cell to see its byte range and status shares.
- **Problem areas.** A sidebar (`F9`) lists all bad, non-scraped and
  non-trimmed areas, filterable by status. Click one to jump to it on the
  map.
- **History.** The rescued share and the read rate over time, kept per
  mapfile across restarts of ddrescuemap. A falling rate often hints at a
  drive that is getting worse.
- **Notifications** when the rescue finishes, when ddrescue stops early,
  when it enters the next phase and when new read errors appear (at most
  every five minutes). Useful for rescues that run for hours or days.
- **Stall detection.** A warning when ddrescue has not saved the mapfile
  for much longer than usual, e.g. because the drive stopped responding,
  or when the process was stopped with Ctrl+Z.
- **Export.** Save the map with a legend as a PNG image (`Ctrl+E`), or copy
  a plain text summary with all figures and the bad areas (`Ctrl+Shift+C`),
  for example for a forum post or a repair shop.
- **Domain mapfiles** (`ddrescue -m`) are taken into account,
  automatically for detected processes or with `--domain`.
- **Fast with large drives and many errors.** The map is drawn as one
  scaled image, and mapfiles are read in the background, so the window
  stays responsive even with hundreds of thousands of mapfile lines.
- Light and dark style following the system, SI or binary units, three
  cell sizes, drag and drop of mapfiles, "Go to position" (`Ctrl+G`).

![A finished rescue with the progress history](docs/finished-light.png)

![An exported image](docs/export-example.png)

## Requirements

- Python ≥ 3.10
- PyGObject with pycairo, GTK ≥ 4.12, libadwaita ≥ 1.6 (≥ 1.8 for the shortcut overview)

These are standard packages on current distributions, for example:

| Distribution | Packages |
|---|---|
| Arch Linux | `python-gobject python-cairo gtk4 libadwaita` |
| Debian / Ubuntu | `python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1` |
| Fedora | `python3-gobject python3-cairo gtk4 libadwaita` |

No pip packages are needed.

## Installation

On Arch Linux, install the [AUR package](https://aur.archlinux.org/packages/ddrescuemap)
with an AUR helper, or by hand:

```sh
paru -S ddrescuemap                  # or yay -S ddrescuemap
# without a helper:
git clone https://aur.archlinux.org/ddrescuemap.git
cd ddrescuemap && makepkg -si
```

On other distributions, install the packages listed under
[Requirements](#requirements) and then ddrescuemap itself (desktop entry
and icon included):

```sh
sudo make install                    # into /usr/local
sudo make install PREFIX=/usr        # or into /usr
```

Or run it directly from the source tree without installing, using
`python3 -m ddrescuemap` instead of `ddrescuemap` below.

`packaging/aur/` holds the PKGBUILD and `.SRCINFO` of the AUR package,
which builds from the release tarball. `packaging/arch/PKGBUILD` builds a
package from the source tree instead (`cd packaging/arch && makepkg -si`).

## Usage

```sh
ddrescuemap                          # find a running ddrescue
ddrescuemap disk.map                 # open a mapfile
ddrescuemap -m domain.map disk.map
ddrescuemap --list                   # print running ddrescue processes
```

### Keyboard shortcuts

| Keys | Action |
|---|---|
| `Ctrl+O` | Open mapfile |
| `F5` | Reload |
| `Ctrl+W` | Close mapfile |
| `F9` | Show or hide problem areas and history |
| `Ctrl+E` | Export image |
| `Ctrl+Shift+C` | Copy summary |
| `Ctrl++` / `Ctrl+−` | Zoom in / out |
| `Ctrl+0` | Show everything |
| `Ctrl+G` | Go to position (`0x1A000000`, `512 MB`, `4 GiB`, `1000s`, `50%`) |
| `Ctrl+?` | Shortcut overview |
| `Ctrl+Q` | Quit |

## How it works

### Finding ddrescue

ddrescuemap reads `/proc/<pid>/comm` of all processes and picks those named
`ddrescue`. Their command line (`/proc/<pid>/cmdline`) is readable for every
user, even if ddrescue runs as root, so no privileges are needed.

ddrescue is called as `ddrescue [options] infile outfile [mapfile]`. To
find the third positional argument, the command line is parsed the way
ddrescue itself parses it:
- options with arguments (`-b 4096`, `-b4096`, `--sector-size=4096`)
- grouped flags (`-fnv`)
- abbreviated long options (`--sector 4096`)
- `--`

A relative mapfile path is resolved against the process' working directory
(`/proc/<pid>/cwd`).

Limitations:
- `/proc/<pid>/cwd` is only accessible for your own processes. If ddrescue
  runs as root *and* was given a relative mapfile path, ddrescuemap lists the
  process but cannot locate the file. Open it manually, or pass an absolute
  path to ddrescue.
- The mapfile must be readable for your user. ddrescue creates it with the
  default permissions (usually world-readable), but a mapfile in `/root` is
  not accessible.

### Reading the mapfile

ddrescue rewrites the mapfile in place every few seconds (more rarely for
large mapfiles, see `--mapfile-interval`). ddrescuemap checks its modification
time once per second and parses it again when it changed. ddrescuemap
only reads the mapfile and `/proc`, never the drives, and runs with a
lower CPU priority (nice 10), so it does not slow down the rescue.

A read can catch the file half-written. It is ignored until the next
check if it does not end with a newline or the file changed while it was
read. A read that ends exactly at a line break looks valid but lacks the
last blocks. Since a mapfile never gets shorter and the rescued amount
never shrinks during a rescue, such a state is only accepted if the file
is still unchanged on the next check (e.g. when a new rescue reuses the
mapfile).

Statuses and colors:

| Mapfile | Meaning | Color |
|---|---|---|
| `+` | rescued | green |
| `?` | non-tried | grey |
| `*` | non-trimmed | yellow |
| `/` | non-scraped | blue |
| `-` | bad sector | red |
| | outside the domain (`-m`) | background |

A cell usually covers many blocks. Its color is a weighted blend of the
statuses *present* in it, independent of how many bytes each covers. The
weights are the same as in ddrescueview (bad sector 80, non-scraped 20,
non-trimmed 12, rescued 5, non-tried 3, outside domain 1). This keeps small
problem areas visible at any zoom level.

### Drawing the map

The map can have well over 100 000 cells on a large screen. Instead of
drawing each cell as a rectangle, ddrescuemap builds an image with one
pixel per cell through a lookup table, scales it up without smoothing and
cuts out the gaps between the cells. On a 3840×2000 area with 156 000
cells and 100 000 mapfile blocks, a redraw takes about 40 ms instead of
100 ms.

Mapfiles are read and parsed in a background thread. A mapfile with
500 000 lines takes about 0.4 s to parse; the window keeps reacting in the
meantime (longest pause of the main loop about 30 ms).

The main loop does not touch the mapfile at all: checking it for changes
and looking for ddrescue processes also run in threads. On a network share
that ddrescue is writing to, a single `stat()` can take seconds.

### Rate and remaining time

The rate is the increase of rescued bytes over the last five minutes,
measured with the modification time of the mapfile. (The "Current time"
in the mapfile header is local time without a time zone and jumps when
daylight saving time begins or ends.) The remaining time is only shown
during the first phase ("Copying non-tried blocks"). It covers the
non-tried data at the current rate. Trimming, scraping and retrying
depend on the number of errors and cannot be estimated meaningfully.

### History and notifications

Each time ddrescue saves the mapfile, its modification time, the rescued
bytes and the bad bytes are recorded. The history is stored in
`~/.cache/ddrescuemap/history/` (one file per mapfile) and restarts when
the mapfile belongs to a new rescue.

"New read errors" means: more bytes are non-trimmed, non-scraped or bad
than at the previous notification. Trimming and scraping only move bytes
between these states or recover them, which is not reported. While the
window is in front, an in-window message is shown instead of a desktop
notification.

ddrescue saves the mapfile at least every save interval (automatic: 30 s
to 5 min, or `--mapfile-interval`). If it has not saved it for twice that
long plus a minute, a banner and a notification say that ddrescue seems
stuck. The process state from `/proc/<pid>/stat` tells why, if it can:
"D" means that ddrescue waits for the drive in an uninterruptible read,
usually because the drive stopped responding; "T" means that it was
stopped with Ctrl+Z or SIGSTOP (this is shown at once). Notifications can be switched off in the main menu.

## Project layout

| Path | Contents |
|---|---|
| `ddrescuemap/mapfile.py` | mapfile parser, statistics, cell aggregation |
| `ddrescuemap/procscan.py` | detection of ddrescue processes via /proc |
| `ddrescuemap/units.py` | formatting, position parsing, rate estimation |
| `ddrescuemap/history.py` | progress history and its storage |
| `ddrescuemap/events.py` | what is worth a notification |
| `ddrescuemap/export.py` | text summary and PNG export |
| `ddrescuemap/loader.py` | reading mapfiles in a worker thread |
| `ddrescuemap/colors.py` | status colors, blending, pixel table |
| `ddrescuemap/widgets.py` | block map, overview strip, progress bar |
| `ddrescuemap/summary.py`, `mapview.py`, `sidebar.py`, `processes.py` | parts of the main window |
| `ddrescuemap/window.py`, `app.py` | main window and application |
| `tests/` | unit tests, GUI tests |
| `tools/check_imports.py` | unused import check (stdlib only) |
| `data/` | desktop entry and icon |
| `packaging/arch/` | Arch Linux PKGBUILD |

The first seven modules don't use GTK and are fully covered by unit tests.

### Tests

```sh
make test       # unit tests
make lint       # byte-compile, unused imports, desktop entry
make gui-test   # GUI tests in a headless sway session (skipped without sway)
make check      # all of the above; run it before committing
```

The GUI tests open real windows, so they only run inside the headless
sway session started by `tests/run-gui-tests.sh` (or when
`DDRESCUEMAP_GUI_TESTS=1` is set explicitly).

## Authors

**Max Roder** · <maxroder@mailbox.org> · [github.com/maxir3](https://github.com/maxir3)

ddrescuemap was developed by Max Roder together with **Claude Opus 5.5**, an
AI model by [Anthropic](https://www.anthropic.com/claude), in Claude Code.
Max set the goals and requirements and made the decisions; Claude wrote
most of the code, the tests and this documentation. Commits that Claude
contributed to carry a `Co-Authored-By` line.

Bug reports and suggestions are welcome by e-mail or as GitHub issues.

## License

GPL-3.0-or-later. See [COPYING](COPYING).

© 2026 Max Roder
