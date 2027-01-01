# mouse-watch

*[Version française](README.fr.md)*

Self-hosted wildlife camera trap for the local network, running on Debian:
live view of RTSP cameras in the browser, motion detection, a photo and
video clip of each passage, automatic false-alarm filtering with
MegaDetector, automatic species identification with BioCLIP 2, tagging by
species, and exportable activity data (times, sun, moon, weather).

> The repository is named mouse-watch; the application installs under its
> technical name, rtsp-web (service, folders and configuration).
>
> The web interface is currently in French. Interface labels are given below
> in French, with their English meaning.

```
Raspberry Pi + camera          Debian server                                   Browsers
(MediaMTX)          ──RTSP──►  MediaMTX (relay) ──WebRTC / HLS───────────────► Live view, Passages,
                               rtsp-web: detection (OpenCV), web UI :8080       Settings
                                   │      └─ automatic sorting and species (MegaDetector, BioCLIP 2, optional)
                                   └── photos and video clips ──► local disk ──► NAS (autofs)
```

## Features

- **Live view** (*Direct*): grid of all cameras in near real time (WebRTC,
  with HLS fallback), digital zoom, image capture, full screen, and a
  detection selector on each tile: *Arrêtée* (off), *Observation*
  (detect only) or *Enregistrement* (recording).
- **Passages**: photos and video clips grouped by day (or by night), with
  playback, download, deletion, tagging by species (editable list) or as a
  false alarm, the box drawn by the detector around the animal, and export
  of activity data for LibreOffice or as CSV. The *Sélectionner* (select)
  button lets you tick several passages (a whole day, or a range with
  Shift + click) to tag them, download them as one ZIP archive or delete
  them at once, up to 500 at a time.
- **Settings** (*Réglages*, per camera), organised in tabs: detection zones drawn freehand on
  the live image, exclusion zones, thresholds, live display of detected
  motion, log of recent detections (kept or discarded, and why, with the
  detector's verdict), video clip and its margins before and after, storage
  and automatic sorting status, species list, and a *Mode d'emploi* (user
  guide) tab describing each setting and its possible values. The interface
  uses a dark theme.
- **Automatic sorting** (version 6): each passage is submitted to
  [MegaDetector](https://github.com/agentmorris/MegaDetector), which tells
  whether it sees an animal, a person or a vehicle. Passages where it sees
  nothing (shadow, leaf, light change) are tagged as false alarms and
  hidden; the kept photo becomes the frame where the animal is best seen.
- **Species identification** (version 6.2): when MegaDetector sees an
  animal, [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2)
  suggests its species among those of your list and some forty species
  common in France. Above a confidence threshold, the passage is tagged
  automatically ("auto"); otherwise the suggestions are shown in the viewer,
  one click away.
- **Phone app** (version 6.3): over HTTPS, for example through Tailscale,
  the interface installs on a phone's home screen as an app (PWA) that
  opens on the Passages page, full screen.

## Installing or upgrading (Debian 12 or 13)

```bash
curl -L -o mouse-watch-7.5.0.tar.gz https://github.com/Matlecyclotron/mouse-watch/archive/refs/tags/v7.5.0.tar.gz
tar xzf mouse-watch-7.5.0.tar.gz && cd mouse-watch-7.5.0
sudo ./install.sh            # or: sudo ./install.sh --sans-ia (without AI)
sudo nano /etc/rtsp-web/config.yaml
sudo systemctl restart rtsp-web
```

Direct download requires a public repository. For a private repository, use
Git on the server, after `gh auth login`:

```bash
git clone https://github.com/Matlecyclotron/mouse-watch.git
cd mouse-watch && git checkout v7.5.0
```

Then open `http://<server-address>:8080/`.

The script installs MediaMTX (pinned version), Flask, Waitress and OpenCV
from the Debian repositories, creates two system users and two services
started at boot: `mediamtx` and `rtsp-web`. It keeps an existing
`/etc/rtsp-web/config.yaml` and reports anything missing for version 6.

Unless run with `--sans-ia`, it also installs automatic sorting and species
identification: a separate Python environment (`/opt/rtsp-web/venv-ai`) with
the CPU build of PyTorch and the `megadetector` and `open_clip_torch`
libraries, and the model weights in `/var/lib/rtsp-web/models` (about 3.5 GB
downloaded once, 3 GB on disk). This requires a 64-bit processor (amd64 or
arm64). The analysis uses about 2.6 GB of memory: with less RAM, swap takes
over, which still gives the same results but more slowly (about 7 s instead
of 1 s per animal). The script warns if RAM and swap together are below
5 GB.

**From version 6.1**: run `sudo ./install.sh` again. It downloads BioCLIP 2
(1.7 GB, verified) and prepares it once. The species of the initial list
receive their Latin name, as do the species you added if their French name
is a known one; you can give the others a Latin name in the *Espèces* tab.
The *Analyser les passages anciens* button also identifies the species of
passages already sorted as "animal". On a server with little RAM, add swap
first (at least 2.5 GB for 2.5 GB of RAM).

**From version 5**: run `sudo ./install.sh` again. The *souris* (mouse) and
*autre animal* (other animal) tags are carried over into the species list.
Passages are now grouped **by day**; for nocturnal animals, add an
`activity` section with `period: night` to `config.yaml`. Automatic sorting
is active as soon as it is installed; the `ai` section of `config.yaml`
tunes or disables it.

**From version 4**: run `sudo ./install.sh` again, then add the `site`
section (latitude and longitude) to `/etc/rtsp-web/config.yaml` to get sun,
moon and weather data. Existing passages are kept; observation durations
are only known from version 5 onwards.

**From version 3**: run `sudo ./install.sh` again. Nothing else is required:
video clips are enabled by default, with a 30-minute buffer. The `video`
section of `config.yaml` changes this duration.

**From version 2**: run `sudo ./install.sh` again, then add to
`/etc/rtsp-web/config.yaml` the `storage` section, `detection: true` on the
camera concerned and, if needed, `rtsp_port` in the `mediamtx` section (see
the `config.yaml` template in the archive).

## Configuration

Settings come in two levels:

- **`/etc/rtsp-web/config.yaml`**, edited by hand: cameras, ports, NAS
  folder, retention, default thresholds. Restart the service after any
  change.
- **The web interface (*Réglages*)**: selector position, zones, thresholds,
  video clip and margins. Applied immediately and stored in
  `/var/lib/rtsp-web/settings.json` (managed by the application).

Excerpt:

```yaml
storage:
  nas_dir: /mnt/nas/cameras              # empty: local storage only
  local_dir: /var/lib/rtsp-web/pending   # buffer while the NAS is unreachable
  keep_days: 0                           # 0 = no general retention limit

video:
  buffer_minutes: 30                     # continuous recording buffer

site:
  # name: "Jardin"
  # timezone: "Europe/Paris"
  latitude: 47.50                        # a hundredth of a degree is precise enough
  longitude: -2.00

weather:
  enabled: true                          # hourly weather from Open-Meteo
  model: best_match                      # or meteofrance_seamless, ecmwf_ifs025…

activity:
  period: day                            # day (birds) or night (nocturnal animals)

ai:
  enabled: true                          # automatic sorting with MegaDetector
  model: /var/lib/rtsp-web/models/md_v1000.0.0-redwood.pt
  on_empty: hide                         # nothing seen: hidden as a false alarm
  species:
    enabled: true                        # species identification with BioCLIP 2
    threshold: 0.85                      # confidence for automatic tagging

cameras:
  - id: jardin
    name: "Jardin"
    url: "rtsp://192.168.1.30:8554/cam"
    detection: true
```

## Storage on the NAS

Photos are filed by camera, then by date:
`/mnt/nas/cameras/jardin/2026-11-12/09-14-37.jpg`, along with a `.json`
record (time, duration, object size, detector verdict).

Each photo is first written on the server, then copied to the NAS as soon as
it responds. A NAS that is off or unreachable blocks neither detection nor
the interface; the interface header shows its status and the number of
photos waiting.

Example autofs mount of an SMB share (packages `autofs` and `cifs-utils`):

```bash
# /etc/auto.master.d/nas.autofs
/mnt/nas  /etc/auto.nas  --timeout=300

# /etc/auto.nas
cameras  -fstype=cifs,rw,uid=rtsp-web,gid=rtsp-web,file_mode=0664,dir_mode=0775,credentials=/etc/nas-credentials  ://192.168.1.10/cameras

# /etc/nas-credentials (chmod 600)
username=...
password=...
```

For an NFS share (package `nfs-common`):
`cameras  -fstype=nfs4,rw  192.168.1.10:/volume1/cameras`, giving the
`rtsp-web` user write access to the folder on the NAS (same numeric ID as on
the server, or a world-writable folder).

Avoid the autofs `--ghost` option: it shows the folder even when the share
is not mounted.

## Video clips

Each recorded passage produces, in addition to the photo, an MP4 clip
covering 2 seconds before the passage starts and 2 seconds after it ends
(margins adjustable from 0 to 10 seconds in *Réglages*). The clip has the
same name as the photo (`02-14-37.mp4`) and follows it to the NAS.

To go back in time before the trigger, MediaMTX records the stream
continuously in `/var/lib/mediamtx/recordings` and deletes anything older
than the buffer duration (30 minutes by default). This recording only runs
for cameras set to *Enregistrement* with the video clip option checked. The
clip is cut without re-encoding a few seconds after the passage ends; it may
start slightly earlier than requested, on the previous keyframe.

If a clip fails, the photo is still kept, and the passage is marked "video
unavailable".

A passage lasts at most one minute (adjustable from 30 seconds to 10
minutes: *Durée maximale d'un passage*, among the thresholds). An animal that
stays longer gives several consecutive passages, each with its photo and
clip: the first one, then its follow-ups ("suite"), recorded regardless of
the delay between passages, so the whole presence is filmed. The gallery
marks them with "suite"; tagging one tags the others, and together they
count as a single passage in the activity data (`suite_de` column of the
export). After 30 minutes of uninterrupted presence, the background is
relearnt, so that an object fallen into the field of view is not recorded
forever.

## Automatic sorting (MegaDetector)

Motion detection reacts to anything that moves: shadows, leaves, insects,
light changes. Each passage it keeps is therefore handed to MegaDetector, a
free model (MIT licence) trained on millions of camera-trap images. It
reports whether it sees an **animal**, a **person** or a **vehicle**, with
a confidence score and the object's bounding box. It does not identify the
species: BioCLIP 2 does (next section).

- Three frames of each passage are analysed (the largest detected blob and
  two others spread over its duration); an animal seen on any one of them
  is enough.
- **Nothing seen**: the passage is tagged "false alarm (auto)" and hidden
  from the Passages page (use the *Fausses alertes* filter to check).
- **Person or vehicle**: handled the same way by default, so pictures of
  passers-by are not kept in view.
- **Animal**: the kept photo becomes the frame where the animal is best
  seen, and its box is shown in the viewer (*Cadre du détecteur* button).
- The copy to the NAS waits for the analysis. The analysis runs at low
  priority in a separate process, so motion detection and the interface
  are not slowed down.

Settings, in the `ai` section of `config.yaml`:

| Key | Role | Default |
| --- | --- | --- |
| `enabled` | turns sorting on | `true` if installed |
| `model` | `md_v1000.0.0-redwood.pt` (most accurate, 3 to 4 s per frame) or `md_v1000.0.0-cedar.pt` (about 4 times faster) | redwood |
| `threshold` | minimum confidence, 0 to 1; lower: fewer missed animals, more false alarms kept | 0.2 |
| `frames` | frames analysed per passage (1 to 6) | 3 |
| `threads` | CPU cores used | 2 |
| `on_empty` | nothing seen: `hide` (false alarm), `delete` or `keep` | `hide` |
| `on_person` | person or vehicle: `hide`, `delete` or `keep` | `hide` |

**False alarm clips.** Confirming a manual false alarm immediately schedules
permanent deletion of the clips for all affected segments. In `hide` mode,
you have seven days from the automatic classification to review the video.
The viewer shows the deadline. Assign a species or choose *Non marqué*
before then to cancel deletion. Photos, thumbnails and metadata follow
the general `storage.keep_days` policy. Clip removal applies even with
`keep_days: 0`. Cleanup resumes when the NAS comes back online. Existing
false alarms are left untouched on upgrade. The AI `delete` option still
removes all files immediately after analysis.

**Passages recorded before sorting.** The *Analyser les passages anciens*
(analyse older passages) button, in the *Tri automatique* card of the
*Réglages* page, submits them one by one to MegaDetector: the photo, plus
two frames from the video clip if there is one. It runs after new
passages, shows its progress and can be stopped and resumed. It never
deletes anything, even with `on_empty: delete`, and does not replace photos
already copied to the NAS. Allow a few seconds per passage (about 12 s with
redwood, under 2 s with cedar).

The *Tri automatique* card on the *Réglages* page shows the detector's
status, the average time per passage and the totals since startup; the
*Dernières détections* table gives the verdict for each passage, including
in *Observation* mode (useful when tuning thresholds).

## Species identification (BioCLIP 2)

When MegaDetector sees an animal, its box is handed to
[BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) (Imageomics, MIT
licence), a model trained on more than 200 million images of living
things. Rather than guessing among thousands of species, it compares the
animal with a closed list of candidates:

- the species of your list that have a **Latin name** (*Espèces* tab of
  *Réglages*; the initial list has them, *Oiseau* and *Autre animal* are
  general categories and are never suggested);
- about forty **reference species** common in France (woodpeckers, wren,
  redstart, weasel, beech marten, voles…), so that an animal missing from
  your list is not forced onto the closest species of the list.

The decision:

- a species of your list reaching the threshold (0.85 by default) **tags the
  passage** with "auto"; check these tags with the *À vérifier* (to check)
  filter of the Passages page, and confirm them with the *Confirmer* button
  (key C) or pick another species;
- otherwise, the three best suggestions are shown in the viewer, with their
  Latin name and confidence; a click tags the passage, and a reference
  species is added to your list at the same time;
- your own tags are never changed; a reference species is never tagged
  automatically.

With a NoIR camera, colours are off and the identification sometimes errs
with high confidence (a cat seen up close at night taken for a weasel, in
our tests). In tests on real photos from the trap, the right species came
first for 6 photos out of 7 (a small sample), with no wrong automatic tag.

Settings, in the `ai.species` section of `config.yaml`:

| Key | Role | Default |
| --- | --- | --- |
| `enabled` | turns identification on | `true` if installed |
| `threshold` | confidence from which a species of the list tags the passage (0.3 to 0.99); lower: more automatic tags, more errors to correct | 0.85 |

To fit in little memory, the published model is split at installation
into an image part (always loaded, read from disk as needed) and a text
part (loaded for a few seconds when the species list changes); the species
names are computed once and cached. Allow about 1 s per animal with enough
RAM, 7 s when swap is used.

## Statistics

The **Statistiques** page (`/statistiques`) opens on the last 30 calendar days
or nights, including the current period. In night mode the evening date selects
a noon-to-noon interval. Choose inclusive dates, a camera and a species, then
select **Appliquer**. ODS and CSV (ZIP) downloads use the displayed filters.

The dashboard groups linked clips into visits and excludes false alarms.
It compares cameras and shows the first and last visit per day or night.
The overall rate uses the sum of monitored hours across selected cameras.
A dash indicates an unavailable rate when coverage is incomplete, monitoring
time is zero or a visit starts outside monitoring. Historical times are estimates.

The **Activité** chart shows visits per 100 monitored hours or visit counts
by day or night. Tap a bar or use the arrow keys to inspect a date.
A cross marks an unavailable value. The orange line starts after seven
consecutive completed periods with valid rates in the selection. It shows
the mean visit count or the rate based on total visits and monitored hours
over those seven periods. Gaps interrupt the line. The chart works without
an internet connection.

The **Actogramme** plots each visit at its local start time. Each row runs
from midnight to midnight in day mode or noon to noon in night mode.
Orange and green lines show sunrise and sunset when coordinates are available.
The lighter area represents daylight. Dashboard filters apply to this chart.

Tap a row to inspect the nearest point. Use the up and down arrows to change
dates and the left and right arrows to browse visits, including overlapping
points. Details include the species, camera and UTC offset. The date buttons
page through groups of 31 rows. An empty row may reflect a monitoring gap.

**Premiers et derniers passages** compares the first and last visit with
sunrise and sunset. For a noon-to-noon night, the references are sunset
and the following sunrise. The camera table shows offsets rounded to the
nearest minute and the solar phase.

The two charts show median offsets and counts by daylight, twilight and
night. Each eligible row represents one completed period per site and camera
with at least one visit, a complete status log, known solar times and all
visits within monitoring intervals. Recorded downtime can still limit
observations. Excluded rows remain visible. A single visit supplies both
times. Dashboard filters apply to this analysis.

**Météo et lune** compares visits per 100 monitored hours by rain,
temperature, cloud cover, wind and relative humidity. Weather observations
are hourly. A positive precipitation total marks the entire hour as wet.
Missing values only exclude the affected factor.

Moon comparisons cover sunset to sunrise, including twilight. They separate
time below the horizon from time above it, grouped by the illuminated
fraction in 25% bands estimated at the midpoint of each interval. This is
an astronomical estimate, not a measurement of light at ground level.

Each camera contributes actual monitored time, including hours without
visits. Hours with incomplete or historical logs or visits outside monitored
intervals are excluded for that camera. Dashboard filters apply to all six
tables. Check durations before comparing rates. Associations alone do not
establish causation.

**Independent events.** The *Délai (min)* field on *Statistiques* defaults
to 0, which disables grouping. At 30 minutes, visits of the same species
on the same camera and site are grouped if the gap from the previous end
to the next start is less than 30 minutes. Each return restarts the timer.
Exactly 30 minutes starts a new event. Untagged visits, unidentified birds
and the generic *Autre animal* category stay separate.

Grouping starts within the selection and can cross midnight. Charts, rates
and summaries count each group at the start of its first visit. The actogram
shows the group size. The API accepts `/api/export.csv?table=heures&delai=30`.
The ODS and ZIP notes record the interval. The *Passages* detail, media
and daily NAS copy stay unchanged. Set the interval to 0 and click *Appliquer*
to restore the original counts.

## Activity data

The application collects what is needed to study activity over time: number
of passages, their times, and their context.

- **Observation periods**: the server records when each camera was actually
  watching (*Enregistrement* position, analysis running). A day with no
  passage can thus be told apart from a day with no monitoring, and
  activity is expressed as passages per hour of observation.
- **Period studied**: `activity` section of `config.yaml`. With
  `period: day` (default, diurnal animals such as birds), passages are
  grouped by day, midnight to midnight, and placed in hours after sunrise
  and before sunset. With `period: night` (nocturnal animals), they are
  grouped by night, noon to noon, and placed in hours after sunset and
  before sunrise. These measures are unaffected by daylight saving time.
- **Species**: in **Passages**, the viewer offers the six most-tagged
  species (keys 1 to 6), the full list, *Fausse alerte* (false alarm, key X)
  and *Non marqué* (untagged, key 0); arrow keys move to the next passage.
  Key C confirms an automatic tag; the *À vérifier* filter lists automatic
  tags and untagged passages with suggestions.
  *Nouvelle espèce…* adds a species; the list can also be managed in
  *Réglages*. The initial list covers common garden birds and mammals.
  False alarms are excluded from the data. Deleting a photo keeps the
  passage in the counts.
- **Sun and moon**: computed on the server from the site coordinates (`site`
  section of `config.yaml`).
- **Weather**: hourly temperature, rain, cloud cover, wind and humidity,
  fetched from [Open-Meteo](https://open-meteo.com) (CC BY 4.0 data, from
  weather models). The server needs Internet access; only the coordinates,
  rounded to a hundredth of a degree (about 1 km), are sent.
- **Settings history**: changes to zones and thresholds are dated, since
  they change what gets detected.

The *Données d'activité* (activity data) card on the *Réglages* page shows
the site coordinates, those sent to Open-Meteo, the weather model
(`weather.model` key: `best_match`, automatic selection, by default;
`meteofrance_seamless` for Météo-France), the grid cell actually used by
the model, and the date of the last update.

On the **Statistiques** page, apply the filters, then choose **ODS** or **CSV (ZIP)**.

- **LibreOffice spreadsheet (.ods)**: a workbook with six sheets,
  *Passages* (one row per passage, with the species and its Latin name, who
  tagged it, the detector's verdict and the species suggested by the
  identification with its confidence), *Heures* (one row per hour and camera),
  *Jours* or *Nuits civiles* (one row per day or night,
  including those with no passage, with passages per species, a presence
  split into several pieces counting as one), *Journées solaires*, *Nuits* and *Notice*
  (meaning of each column);
- **CSV (.zip)**: the same tables as text files.

Every morning, the full data set is also copied as CSV to the
`statistiques/` folder on the NAS. For scripts, a direct address is
available:
`http://<server>:8080/api/export.csv?table=passages&depuis=2026-11-01`
(`table=heures`, `table=jours` or `table=nuits` for summaries, `jusqu` (until),
`camera` and `retenus` are also accepted: `tous` (all), `identifies`
(identified only) or a species key, e.g. `retenus=merle-noir`). Column names and values are in French;
the *Notice* sheet and `LISEZMOI.txt` describe them.

A passage measures activity, not a number of animals: the same animal may
pass several times, and entering cannot be told apart from leaving.

### Checking exports and comparing cameras

After correcting a species, export the same completed dates with the same
filters. For each camera and site, sum the visits in *Heures*, including zero
rows. When all cycles can be calculated, the total should match *Journées
solaires* and *Nuits* combined, including partial nights. Compare monitored
seconds too. *Passages* lists individual segments and may have more rows.

Compare rates over reliable windows using actual monitoring time. With 12
visits in 60 hours and 9 in 30 hours, the cameras recorded 20 and 30 visits
per 100 hours respectively. The pooled rate is 100 × 21 / 90, or 23.33 visits
per 100 camera-hours. Both cameras may have recorded the same animal.

### Solar days and nights since 6.8

Both tables are available in either `activity.period` mode. Day mode retains
*Jours*. Night mode retains the noon-to-noon summary under *Nuits civiles*
(`nuits.csv`, `table=nuits`).

- **Journées solaires** (`journees_solaires.csv`, `table=journees_solaires`)
  runs from sunrise inclusive to sunset exclusive. The first and last two
  hours are measured from the actual solar boundaries. They overlap on
  days shorter than four hours.
- **Nuits** (`nuits_solaires.csv`, `table=nuits_solaires`) runs from sunset
  inclusive to the next sunrise exclusive, dated by sunset. Evening and morning
  twilight flank deep night (sun below −12°). Compare moon up (positive altitude)
  and moon down across the whole night or within deep night alone. These
  comparisons overlap.

Each row covers one camera and site. Date filters, export time and site changes
clip the window. One civil date can include the end of one night and the start
of the next, both flagged as partial. Local times include the UTC offset.
The monitoring history has its own coverage indicator. Cycles without site
coordinates or computable solar boundaries are omitted.

First and last visits and their offsets are provided overall and by species.
Filter by species for its rates in each window. Weather summaries cover the
included window and monitored seconds separately. Values are assumed constant
and rainfall evenly distributed within each UTC hour. Missing data during any
part of the relevant time leaves the corresponding aggregate blank. Upgrading
from 6.7 requires no database migration or configuration changes.

### Hourly activity since 6.7

The *Heures* sheet and `heures.csv` cover each UTC hour up to export time,
including hours without events. Local date, time and UTC offset distinguish
the 23 or 25 hours on clock change days in France. A site change splits the
interval. Day or night mode sets the date filter boundaries.

Monitored seconds are split into daylight (sun at or above −0.833°), morning
and evening twilight, and deep night (below −12°). Moon-up seconds are separate.
Altitudes describe the midpoint. Astronomy fields stay blank without coordinates.

Groups are mutually exclusive. Birds include unidentified birds. Rodents include
the mouse category, red squirrel, both reference voles, brown rat and garden
dormouse, including custom mammals with matching scientific names. Other tagged
animals and untagged passages are separate. Each retained species gets a column
named `espece_<key>`. Manual tags take precedence, followed by the first identified
segment. A split visit counts at the start of its first segment, even across
hours. *Passages* keeps individual segment tags and excludes continuations
marked as false alarms. Each export reflects current tags.

Filter by species (e.g. `retenus=souris`) for its rate. Multiply total passages
by 100 and divide by total monitored hours, including observed zero counts.
Exclude windows with unknown or partial coverage and, for weather comparisons,
hours missing the relevant variable. Short durations may yield large rates.
Rates per 100 hours require positive monitored time and complete or historical
coverage. If any counted visit starts outside a recorded monitoring interval,
the count remains visible and the rate stays blank. This check applies separately
to the total and each group. The existing hourly rate in the summary retains its 15-minute threshold.

### Data collection since 6.6

Each camera logs state changes immediately and checkpoints about every ten seconds.
Learning and suspended analysis are excluded. After more than three seconds without
confirmation of active analysis, monitoring ends at the last confirmation. Time
between the last checkpoint and a restart remains unknown.

The *Couverture* column indicates how much of the camera state history is known.
Complete coverage can include a known stop (zero hours, blank count). Positive
monitoring time without events gives a zero count. Partial coverage keeps known
durations and events with a blank rate. Unknown monitoring time stays blank.
Older observations are marked *historique* and retain their original precision.

Optional `site.name` (default “Site”) and `site.timezone` (server time zone by
default, e.g. `Europe/Paris`) apply to exports. The UTC offset distinguishes
repeated local hours. Changing the name, coordinates or time zone starts a new
period on restart. A day or night spanning two sites produces two rows. Check
the site before upgrading. Earlier data is assumed to belong to the first
configured site because past moves cannot be reconstructed.

Weather for the current site is refreshed every six hours. A daily check looks
for gaps over the last 92 days. Rain for 08:00 covers 08:00–09:00 using the
09:00 accumulation. Incomplete totals stay blank. SQLite migrates automatically.
Back up `events.db` with the service stopped before upgrading to allow rollback.

## Tuning detection

1. In *Réglages*, draw the zone to watch (the ground where birds land, a
   burrow entrance). If needed, add an exclusion zone over anything that
   moves in the wind.
2. Switch to *Observation* for a first day: nothing is recorded, but the
   *Dernières détections* (recent detections) table shows what was kept or
   discarded, and why.
3. Adjust the thresholds:

   | Threshold | Effect | Default |
   | --- | --- | --- |
   | Minimum size | discards anything smaller (insects, leaves) | 2 % |
   | Sensitivity | contrast needed to see motion | 6/10 |
   | Persistence | consecutive frames before a passage is kept | 2 |
   | Delay between passages | a bird pecking around gives a single photo | 20 s |
   | Maximum passage duration | beyond it, the presence continues in a "follow-up" | 1 min |

   With automatic sorting, permissive thresholds work best: extra false
   alarms are removed by MegaDetector, whereas an animal missed by motion
   detection is lost.

4. Switch to *Enregistrement*.

Sudden changes across the whole image (infrared lighting switching on,
exposure changes) are ignored automatically.

## Network

| Port | Use |
| --- | --- |
| 8080/tcp | web interface |
| 8889/tcp | WebRTC (connection setup) |
| 8189/udp | WebRTC (video) |
| 8888/tcp | HLS (fallback) |
| 8554/tcp | RTSP re-streamed by the server (optional: VLC, recorder) |

The MediaMTX playback service (9996/tcp) only listens on the server itself:
there is no need to open it.

## Phone app (Tailscale)

The interface can be installed on a phone as an app (PWA): home-screen
icon, full screen, a "server unreachable" page when the connection is down.
Installation requires HTTPS. Without exposing the server to the Internet,
[Tailscale](https://tailscale.com) provides it:

1. In the Tailscale admin console (*DNS*), enable **MagicDNS** and
   **HTTPS Certificates**.
2. On the server: `sudo tailscale serve --bg 8080`, then
   `tailscale serve status` shows the address
   `https://<server>.<tailnet>.ts.net` (the setting survives a reboot).
3. On the phone: install Tailscale, sign in to the same account, open that
   address, then:
   - **Android (Chrome)**: menu ⋮ → *Install app*;
   - **iPhone (Safari)**: *Share* → *Add to Home Screen*.

The app opens on the Passages page: browse, view and tag passages. It
updates itself with the server, and only keeps the "server unreachable"
page in its cache: passages, photos and clips always come from the server.
Live view does not work through `tailscale serve`: MediaMTX's WebRTC and HLS
ports are not relayed over HTTPS.

## Operation

```bash
systemctl status mediamtx rtsp-web
journalctl -u rtsp-web -f          # cameras, detection, passages, NAS
journalctl -u mediamtx -f          # video connections
curl http://localhost:8080/healthz
```

## Limitations

- **Access**: no authentication; the interface is meant for a trusted local
  network. Do not expose it to the Internet without a reverse proxy with
  HTTPS and authentication. Through Tailscale, access is limited to the
  devices of your tailnet (and its ACLs).
- **Codec**: WebRTC plays H.264 everywhere; H.265 only plays in some
  browsers.
- **Load**: detection decodes the full camera stream; the analysis itself,
  done at 320 pixels wide, is lightweight. Automatic sorting and species
  identification use two cores for a few seconds per passage and about
  2.6 GB of memory (RAM, or swap at a slower pace); if passages arrive
  faster than they can be processed, they wait their turn (up to 200).
- **Species**: identification only chooses among the candidate species
  (your list and the reference species). With a NoIR camera, colours are
  off: check automatic tags, especially at night.
- **Server disk**: the video buffer uses 1 to 2 GB per hour and per camera
  in 1080p, i.e. 0.5 to 1 GB with the default setting. Each clip weighs 1 to
  3 MB on the NAS.
- **Language**: the interface, configuration comments and logs are in French.

## Code layout

| File | Role |
| --- | --- |
| `app.py` | startup, web pages and API |
| `mediamtx.py` | registers cameras with MediaMTX, stream status |
| `detection.py` | motion detection (OpenCV) |
| `storage.py` | photos: local write, copy to the NAS, SQLite index |
| `settings.py` | interface settings (`settings.json`) |
| `recording.py` | video clips, cut from MediaMTX continuous recording |
| `surveillance.py` | camera state history |
| `solar.py` | solar day and night summaries |
| `activity.py` | monitoring intervals and hourly summaries |
| `stats.py` | observation periods, weather, activity data tables |
| `astro.py` | sun and moon, computed locally |
| `export.py` | ODS (LibreOffice) and CSV export |
| `species.py` | species list, Latin names, reference species |
| `ai.py` | automatic sorting and species identification: queue, decision, actions |
| `ai_worker.py` | MegaDetector and BioCLIP 2 process, run inside `venv-ai` |
| `templates/`, `static/` | web interface |

## Development

```bash
sudo apt install python3-flask python3-yaml python3-opencv python3-numpy
mediamtx mediamtx.yml &
# in config.yaml: point storage.state_dir and storage.local_dir to a local folder
python3 app.py -c config.yaml -v
```

## License

mouse-watch (technical name: rtsp-web) is free software, released under the
[GNU GPL version 3 or later](LICENSE) (GPL-3.0-or-later). You may use,
study, modify and redistribute it; any modified version you redistribute
must be under the same license, with its source code.

The components used keep their own licenses: MediaMTX (MIT), Flask and
Waitress (BSD, ZPL), OpenCV and hls.js (Apache 2.0), all compatible with
GPL-3.0.
