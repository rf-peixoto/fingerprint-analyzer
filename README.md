# Fingerprint analyzer

A small Flask app that reads a fingerprint image and shows its pattern, minutiae,
cores and deltas, ridge measurements, image quality and file metadata, with SHA-512
and BLAKE2b hashes. It can combine several images of the same finger into one larger
print, compare two prints, and turn a print into a 3D model for looking at or printing.

![The sample print with its points marked, beside its 3D model](static/preview.png)

This is a study project. Fingerprints are personal data: only use prints that are your own, or
that you have permission to use. Do not use the results to identify or judge people, or the
models to pass as someone else.

## Run it

You need Python 3.10 or newer.

```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 and choose an image (PNG, JPEG, TIFF, BMP and others).
If port 5000 is taken, set the `PORT` environment variable to another number.

## How it copes with imperfect images

| Problem | What the app does |
|---|---|
| Different sizes and resolutions | Measures the ridge spacing and rescales every print to the same spacing |
| Tilted, sideways or upside down | Uses the outline, core and delta to turn the print upright |
| Low contrast, uneven light | Evens out brightness and contrast region by region |
| Noise, dry or broken ridges | Filters each spot along its own ridge direction |
| Mild blur | The same filtering restores ridges, and the blur is reported |
| Light ridges on dark | Detected when the background shows; otherwise set "Ridge color" |
| Not a fingerprint, or unreadable | Refused with a reason, or shown with a warning |

## Several images of one finger

Choose or drop up to 10 images. Each is analyzed on its own, then attached to the others
using the points they share, a gentle correction for stretched skin, and a check that the
ridges themselves coincide. Images that fail are left out with a reason, and you can
overrule that. The images must overlap.

Results are kept in memory for up to 30 minutes, so adding one more image only analyzes
the new one. "Start over" clears them.

## Patterns

| Pattern | Checked on |
|---|---|
| Loop, opening left or right | real scans and generated prints |
| Whorl | real scans and generated prints |
| Tented arch | generated prints and one real print |
| Plain arch, low to steep | generated prints only |
| Whorl subtypes: plain, double loop, accidental | generated prints. Plain also came up in real scans |
| Whorl subtype: central pocket loop | not checked separately |

The app gives a chance for each pattern. A small model (`pattern_model.json`) turns what is
visible (cores, deltas, steepness, bend, and how far the print reaches) into those
chances. It was fitted on 5,198 generated ridge layouts, never on real scans. "Undetermined"
means no pattern reaches 50%, or the print is too unclear.

On the 80 real scans, 73 were right, 5 were "Undetermined" and 2 were wrong. "Loop, side
unclear" counts as right for a loop. The generator was adjusted after looking at how the
real scans differed from it, so expect somewhat weaker results elsewhere. The right answer
for each finger was read by eye, not by an examiner.

Set the hand under "Which finger is this?" to learn whether a loop is ulnar or radial.

## Pores and ridge edges

These need a scan of about 900 ppi or more. In generated prints, 99% or more of closed pores were
found and none were called open. Open pores are harder: with wide channels 74% were found,
with narrow ones 14%. On one realistic artificial sample (L3-SF) the marks were checked by
eye. No real 1000 ppi scan was available for testing.

## Estimates (study only)

The "Estimates" tab shows what research has tried to read from fingerprints. These are weak hints
about groups, not facts about a person, and must not be used to judge anyone.

- **Sex:** compares ridge density with 22 published groups. Even with perfect measurements it could
  be right only about 64% of the time for people drawn from those groups, against 50% for guessing.
  Density is worked out from ridge spacing, not counted by hand as in the studies.
- **Age:** can hint at a child or an adult. Adult age cannot be read from ridges.
- **Health:** lists what studies report about groups with that pattern. It gives no risk and no
  diagnosis.

Sex and age need a real scale. If the scale were guessed from average ridge spacing, the answer
would be circular. None of these were checked on people whose sex or age is known. Sources are
linked in the app and listed in `traits.py`.

## Scale

The app uses the first of these that it has:

1. a resolution you enter, or work out with "Measure it in the picture" from a ruler or coin
2. the resolution saved in the file, if it is believable for a finger
3. the camera's saved distance and lens (few phones save the distance)
4. an estimate from the print itself

"Guess the scale" refines the last one. It compares the print with published tables and shows a best
guess with a range that should hold about 8 times in 10. Hints about sex, age and the kind of image
choose which parts of the tables apply.

| Clue | Compared with | How it did |
|---|---|---|
| Ridge spacing | 22 published groups of men and women, a formula for children, and 10 fingers measured with this app | Typical error 6%, at worst 24%. The old fixed average was typically 12% off |
| Camera tilt, for photos | How evenly ridges are spaced in all directions on flat scans | On artificially tilted copies it removed about half of the error at 40° or more. Smaller tilts usually go unnoticed |
| Size of the print, if it is a complete flat press | NIST's measurements by sex, age and finger | Could not be checked: the test scans are cut off at the sides |

The errors come from the 80 scans described below, whose true scale is 500 ppi. Each finger was left out
of the table while its own scale was guessed. They are students' fingers, so expect larger errors for
other people. In 80 of 80 scans the true value was inside the range when no hints were given. A wrong hint makes
the guess worse. Hints for children, and real photos, were not tested.

An estimate never counts as a real scale, so it does not switch on the sex and age estimates. They would
only repeat the assumption that went in.

## 3D models

The "3D" panel maps the print onto the triangles of a model, so the ridges bend with the faces.

| Setting | What it does |
|---|---|
| Set up for | Fills in starting values for looking, a resin printer or a filament printer, and checks whether the ridges are coarse enough to print |
| Shape | A finger, or a flat plaque with raised ridges |
| Width | 10 to 150 mm. Everything grows with it, ridges and relief included |
| Body | Hollow and open at the base, only the side with the print, or solid |
| Wall | Thickness, measured from the bottom of the valleys. Reduced if it would not fit inside the tip |
| Relief | Off, real size, 3× or 5×. Needs High or Very high detail |
| Direction | As in the image, or mirrored |
| Detail | Four levels, from low poly to about 300,000 triangles |

"Real size" is 0.1 mm from valley to top on a finger 17 mm wide, a published average. The height of
your own ridges cannot be read from a flat print, and the finger is a typical shape, not yours.

A print is a mirror image of the finger that left it. For an ink or scanner print, "Mirrored"
matches the real finger. For a photo of a finger, "Same as the image" does.

Files: 3MF and STL for slicers, in millimeters, and OBJ with a texture for 3D programs. The printer
starting values are rules of thumb and were not tested on real printers.

## Report

"Create report" in the top bar builds a document for reading: a plain summary first, then the pattern,
image quality and ridge details, with point lists and file details at the end. Add a title
and notes, choose what to include, then print it or save it as a PDF. Comparisons have
their own report.

## What was measured

All checks use 80 public sensor scans (10 fingers, 8 captures each, FVC2002 DB1 set B),
which are not included here. Limits and ratings were tuned on the same scans, so expect
somewhat weaker results on other material.

**Minutiae against an independent program.** NIST's detector (NBIS mindtct) confirmed 89%
of this app's points. By chance it would be 19%. Agreement rises with the rating:

| Rated | Confirmed by NBIS |
|---|---|
| 92% or more | 96% |
| 85 to 92% | 92% |
| 70 to 85% | 86% |
| 50 to 70% | 72% |
| Below 50% (hidden at first) | 62% |

The two agree on ending versus split for 75% of shared points. That distinction often
depends on ink and pressure. NBIS also reports many points this app does not. In a sample
of 24 looked at by eye, nearly all were pores, small gaps or touching ridges.

**Combining images.** With 2 to 4 images of a finger, checked against a merge of 4 others:

| | Main image alone | Combined |
|---|---|---|
| Points found | 40 | 51 |
| Area | 100% | 125% |
| Same pattern type as the other merge | 85% | 95% |
| Shown points found again in the other merge | 91% | 88% |

The last row dips because a combined print also includes weaker points near its edges.
Their ratings reflect it: points seen in 4 of 4 images were found again 98% of the time,
and those seen in 1 of 3 images 70%. Images of another finger were let in 0 times out of
120, and 96% of the right ones were accepted.

**Comparing two prints**, all possible pairs:

| | "same finger" | "inconclusive" | "different" |
|---|---|---|---|
| Same finger (280 pairs) | 252 | 19 | 9 |
| Different fingers (2,880 pairs) | 0 | 532 | 2,348 |

**Damaged copies** of 11 prints: share of the original minutiae that were found again.

| Change | Found again |
|---|---|
| Rotated 20 to 180 degrees | 90 to 95% |
| Low contrast or uneven light | 94 to 96% |
| Strong grain | 81 to 92% |
| Heavy JPEG compression | 94% |
| Mild blur | 77% |
| Strong blur | 29%, not reliable |
| Rotation, blur, low contrast and grain together | 68% |

## Limits

- "Possible creases" are long pale lines across the ridges. Some are gaps in the ink.
- The ISO 19794-2 template follows the published layout but was not tried in other
  software. If the resolution is unknown, the file carries the estimated one.

- Minutiae are automatic candidates. Some are false and some are missed.
- Without a real scale, sizes in mm are estimates and come with a likely range. A picture alone cannot
  give its exact size: a near small finger and a far large one look the same. See "Scale" above.
- "Loop, opening left" describes the image. Which hand or finger it is cannot be told from it.
- Photos of a bare finger may work but were not tested. Crop to the fingertip, and try "Light ridges".
- Smudged crime-scene marks and prints on patterned surfaces usually fail.
- Most whorl subtypes and the tracing need both deltas in view. They were not checked against an
  examiner's reading.
- Combined prints can show small mismatches at the joins, because skin stretches differently
  each time.
- Identity is never inferred, only whether two prints look alike. A comparison score is not evidence.

## Privacy

Uploads are never written to disk. Results stay in memory for up to 30 minutes, or until
you press "Start over" or stop the app. A project file you download contains the
fingerprint pictures, so store it with care. "Recent prints" is off at first. If you turn it on, your
last 8 prints are kept in this browser, where anyone using it can open them, until you delete them
or turn it off. The app listens only on your own computer.
Before putting it on a network, add a login and HTTPS and run it with a production server
such as Waitress or Gunicorn (one process, several threads), because fingerprints are
sensitive biometric data.

## Files

- `analyzer.py`: the analysis engine, usable without the web app: `analyse(bytes).report`
- `traits.py`: the study-only estimates, scale guesses and their published sources
- `scaleguess.py`: the scale estimate, its tables and their sources
- `pattern_model.json`: the fitted numbers behind the pattern chances
- `merge.py`: joins several results of one finger: `merge(results, names).report`
- `app.py`: web routes. `POST /api/analyze` (one or more `image` files) and `POST /api/compare`
  (`image_a`, `image_b`) answer in one request. `POST /api/jobs/analyze` does the same in the
  background, with progress at `GET /api/jobs/<id>`
- `templates/`, `static/`: the page
- `static/mesh-worker.js`: builds the 3D models and files in the background. `finger3d.js` shows them
- `static/recent.js`: recent prints, kept in the browser
- `tests/`: automated tests on synthetic prints (`pip install pytest`, then `python -m pytest`). The
  tests of the 3D models also need Node.js 18 or newer and are skipped without it

## Keyboard

Left and right arrows step through the points, `+`, `-` and `0` zoom, Delete marks a point as wrong,
and Escape clears the selection. Ctrl+Z and Ctrl+Y undo and redo your edits. In the 3D view the arrows
turn the model.
