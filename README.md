# AURA Historical Web Radar Imagery Tool

Browse and download historical single-radar reflectivity images from the Australian Unified Radar Archive (AURA).

**Open the tool: https://joshua-wx.github.io/aura-webtools/**

Choose a radar, a date and a range (64 or 128 km). The page shows every scan of that day as an animation and offers the images as a zip of PNG files. **All dates and times are UTC.**

This is not an official Bureau of Meteorology product.

## How it works

The site is static and has no server. Your browser downloads the daily ground reflectivity zip (about 100-150 MB) directly from NCI THREDDS, using the historical dataset first and the operational dataset if the day is missing, then draws the images over pre-built basemaps.

| Folder | Contents |
|---|---|
| `web/` | the website: HTML, JavaScript, basemaps and the radar index |
| `basemap/` | Python scripts that build the files in `web/assets/` |

Pushing to `main` publishes `web/` to GitHub Pages.

## Run locally

The page must be served over HTTP; it will not run if `index.html` is opened as a file.

```bash
cd web
python -m http.server 8000
```

Then open http://localhost:8000.

## Rebuild the basemaps and radar index

This needs access to the NCI project `rq0` and Python with `numpy`, `scipy`, `matplotlib`, `pillow`, `cartopy`, `shapely`, `pyproj` and `netCDF4`.

```bash
# add new radars; radars already listed in radars.json are skipped
python basemap/build_assets.py web/assets

# scan a radar again, for example after it has moved
python basemap/build_assets.py web/assets --radar_ids 38 --rescan
```

## Data

Both datasets are licensed [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) (non-commercial use only).

- Bureau of Meteorology, J. S. Soderholm, J. Pudashine and M. Curtis, 2026: AURA - Historical Ground Reflectivity (version 2026). National Computational Infrastructure. https://doi.org/10.25914/7asr-3z48
- A. Seed, M. Curtis and C. Velasco-Forero, 2022: AURA - Operational Radar Rainfields 3. NCI Australia. https://doi.org/10.25914/DTTK-H476

## Licence

The code is released under the [MIT licence](LICENSE). That licence does not cover:

- the radar data and images made from it (CC BY-NC 4.0, see above)
- [h5wasm](https://github.com/usnistgov/h5wasm) and [fflate](https://github.com/101arrowz/fflate), bundled in `web/vendor/` under their own licences
- map data in `web/assets/maps/`: SRTM terrain, [GSHHG](https://www.soest.hawaii.edu/pwessel/gshhg/) coastline (Wessel and Smith, 1996, https://doi.org/10.1029/96JB00104) and [Natural Earth](https://www.naturalearthdata.com/) borders and towns
- text in the images, drawn with the [DejaVu fonts](https://dejavu-fonts.github.io/)
