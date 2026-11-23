# Rescuemap

A live view of [GNU ddrescue](https://www.gnu.org/software/ddrescue/)
rescues for the Linux desktop.

Start Rescuemap while ddrescue is running. It finds the process on its
own, opens its mapfile and keeps the view up to date: how much has been
rescued, where the read errors are, what ddrescue is doing right now, how
fast it is going and how long the current pass will still take.

![Rescuemap following a running ddrescue](docs/live-dark.png)

Rescuemap is a new implementation inspired by
[ddrescueview](https://sourceforge.net/projects/ddrescueview) by Martin
Bittermann. It is written in Python with GTK 4 and libadwaita and needs
nothing beyond these system libraries.

## Features

- **Finds running rescues automatically.** Without arguments, Rescuemap
  looks for `ddrescue` processes, works out their mapfile from the command
  line and opens it. If none is running, it waits and attaches as soon as
  one starts. Several rescues at once can be switched in the header bar.
- **Live updates.** The mapfile is re-read whenever ddrescue saves it. A
  "Live" badge shows that the process is still running; when it exits, the
  final state stays on screen.
- **Rate and remaining time**, calculated from the timestamps ddrescue
  writes into the mapfile, so they do not depend on how often it saves.
- **Block map** of the whole input. Each cell shows the mix of statuses it
  contains, with errors dominating: a single bad sector in a large cell is
  still shown in red.
- **Zoom and inspect.** Scroll to zoom around the pointer, drag to move,
  double-click to zoom in, right-click to zoom out. The strip above the map
  shows the whole input and the zoomed range; click it to jump. Hover or
  click a cell to see its byte range and status shares.
- **Domain mapfiles** (`ddrescue -m`) are taken into account,
  automatically for detected processes or with `--domain`.
- Light and dark style following the system, SI or binary units, three
  cell sizes, drag and drop of mapfiles, "Go to position" (`Ctrl+G`).

![Zoomed in on an area with read errors](docs/zoom-light.png)

![A finished rescue with 40 bad areas](docs/finished-dark.png)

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

## Usage

Run directly from the source tree:

```sh
python3 -m rescuemap                 # find a running ddrescue
python3 -m rescuemap disk.map        # open a mapfile
python3 -m rescuemap -m domain.map disk.map
python3 -m rescuemap --list          # print running ddrescue processes
```

Or install it (desktop entry and icon included):

```sh
sudo make install                    # into /usr/local
sudo make install PREFIX=/usr        # or into /usr
```

On Arch Linux, `packaging/arch/PKGBUILD` builds a package from the source
tree:

```sh
cd packaging/arch && makepkg -si
```

### Keyboard shortcuts

| Keys | Action |
|---|---|
| `Ctrl+O` | Open mapfile |
| `F5` | Reload |
| `Ctrl+W` | Close mapfile |
| `Ctrl++` / `Ctrl+−` | Zoom in / out |
| `Ctrl+0` | Show everything |
| `Ctrl+G` | Go to position (`0x1A000000`, `512 MB`, `4 GiB`, `1000s`, `50%`) |
| `Ctrl+?` | Shortcut overview |
| `Ctrl+Q` | Quit |

## How it works

### Finding ddrescue

Rescuemap reads `/proc/<pid>/comm` of all processes and picks those named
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
  runs as root *and* was given a relative mapfile path, Rescuemap lists the
  process but cannot locate the file. Open it manually, or pass an absolute
  path to ddrescue.
- The mapfile must be readable for your user. ddrescue creates it with the
  default permissions (usually world-readable), but a mapfile in `/root` is
  not accessible.

### Reading the mapfile

ddrescue rewrites the mapfile in place every few seconds (more rarely for
large mapfiles, see `--mapfile-interval`). Rescuemap checks its modification
time once per second and parses it again when it changed. A file that is
caught half-written (no final newline) is ignored until the next check.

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

### Rate and remaining time

The rate is the increase of rescued bytes over the last five minutes,
measured with the "Current time" that ddrescue writes into the mapfile
header. The remaining time is only shown during the first phase
("Copying non-tried blocks"). It covers the non-tried data at the current
rate. Trimming, scraping and retrying depend on the number of errors and
cannot be estimated meaningfully.

## Project layout

| Path | Contents |
|---|---|
| `rescuemap/mapfile.py` | mapfile parser, statistics, cell aggregation (no GUI) |
| `rescuemap/procscan.py` | detection of ddrescue processes via /proc (no GUI) |
| `rescuemap/units.py` | formatting, position parsing, rate estimation (no GUI) |
| `rescuemap/colors.py` | status colors and blending |
| `rescuemap/widgets.py` | block map, overview strip, progress bar |
| `rescuemap/window.py`, `app.py` | main window and application |
| `tests/` | unit tests (`make test`) |
| `data/` | desktop entry and icon |
| `packaging/arch/` | Arch Linux PKGBUILD |

Run `make check` before committing: it runs the unit tests, byte-compiles
everything and validates the desktop entry.

## Authors

**Max Roder** · <maxroder@mailbox.org> · [github.com/maxir3](https://github.com/maxir3)

Rescuemap was developed by Max Roder together with **Claude Opus 5.5**, an
AI model by [Anthropic](https://www.anthropic.com/claude), in Claude Code.
Max set the goals and requirements and made the decisions; Claude wrote
most of the code, the tests and this documentation. Commits that Claude
contributed to carry a `Co-Authored-By` line.

Bug reports and suggestions are welcome by e-mail or as GitHub issues.

## License

GPL-3.0-or-later. See [COPYING](COPYING).

© 2026 Max Roder
