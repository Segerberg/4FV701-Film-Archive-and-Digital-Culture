# The Internet Archive's automatic thumbnails in Prelinger Home Movies

The Internet Archive generates thumbnails for every film at a fixed interval (every 30 or 60 seconds) and, for older uploads, an animated GIF. These images describe the films in search results and item pages, yet they are chosen by the clock, not by what they show.

This repository examines the first thumbnail of every item in the [Prelinger Home Movies](https://archive.org/details/prelingerhomemovies) collection (about 2,600 films) and tests a simple improvement:

1. **What does the first thumbnail show?** Every first thumbnail was classified manually as *film*, *blank* or *archive slate*, with the film gauge noted where perforations are visible. The result is published as a contact sheet with statistics per upload period.
2. **Can a better frame be chosen without AI?** Thumbnails that are black, burnt out, flat or show the archive slate are detected with the ffmpeg filter `signalstats` and image fingerprints. For each one, a short window of the film is streamed from archive.org, and several methods pick a replacement frame: two simple ffmpeg rules and, for comparison, trained image-quality models (BRISQUE, TOPIQ and others via [pyiqa](https://github.com/chaofengc/IQA-PyTorch)).


## Requirements

Python 3.10 or later, [ffmpeg](https://ffmpeg.org) on the path, and:

```
pip install numpy pillow scipy
pip install pyiqa          # optional, for the image-quality models
```

## Replicating the analysis

Run the scripts in this order from the same folder. Every script has `--help`, and most have `--limit` for a quick test run.

```
python fetch_metadata.py --collection prelingerhomemovies     # metadata/, inventory.csv, gifs/
python fetch_thumbnails.py                                    # thumbnails/
python measure_thumbnails.py                                  # analysis/measurements.csv, films.csv
python detect_gauge.py                                        # analysis/gauge_suggestions.csv
```

**Contact sheet of the first thumbnails**

```
python review_tool.py                                         # review.html
```

Open `review.html` in a browser and classify the images (keys 1–3 for the category, Q–T for the gauge, A for a tag, Enter to accept a suggestion). Export the result with *Export CSV*, then:

```
python build_contact_sheet.py --review review_YYYY-MM-DD.csv  # site/index.html
```

The `site/` folder can be published as it is, for example with GitHub Pages.

**Replacement frames**

```
python quality_thumbnails.py                                  # analysis/quality.csv, quality.md
python replacement_frames.py --limit 20 --seed 42             # replacements/comparison.html
```

`replacement_frames.py` streams only a short window of each film and can be stopped and resumed. Choose methods with `--methods nearest,best_exposed,brisque,topiq_nr`; without pyiqa only the two ffmpeg methods run. Use `--selection all` to cover every unusable thumbnail, not just the first one.

## Notes

- Upload periods refer to when an item was added to the Internet Archive, not when the film was shot.
- The archive slate is recognised because the same image appears at the start or end of many items. A collection's own standard leader can be counted as a slate in the same way.
- Intertitles (white text on black) are measured as black by `signalstats`, although the manual review counts them as film.
- Thumbnails are derived by the Internet Archive; rights are as stated on each item page.