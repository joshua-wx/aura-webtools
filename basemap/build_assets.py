"""
Pre-build the static assets of the radar web page: a basemap pair for every radar
location, the legend, the caption glyphs and the radar index (radars.json).

Joshua Soderholm - 4 December 2026
"""

import argparse
import csv
import datetime
import glob
import json
import os
import warnings
import zipfile

import matplotlib
import netCDF4
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import build_basemap
import preview

# glob of daily zips for one radar, in order of source priority
SOURCE_PATTERNS = (
    "/g/data/rq0/hist_gndrefl/v2026/{radar_id}/*/*.gndrefl.zip",
    "/g/data/rq0/rainfields3/{radar_id}/*/gndrefl/*.gndrefl.zip",
)
SITE_LIST_FNAME = "/g/data/rq0/level_1/odim_pvol/radar_site_list.csv"
GRID_SIZES = (512, 600)  # cells across the supported 0.5 km grids

# time zone of each state, used to show a UTC day in local time
STATE_TIMEZONES = {
    "ACT": "Australia/Sydney",
    "NSW": "Australia/Sydney",
    "NT": "Australia/Darwin",
    "QLD": "Australia/Brisbane",
    "SA": "Australia/Adelaide",
    "TAS": "Australia/Hobart",
    "VIC": "Australia/Melbourne",
    "WA": "Australia/Perth",
}
# radars whose listed state does not give their time zone
# (Halls Creek, Giles, Eucla, Norfolk Island)
RADAR_TIMEZONES = {
    39: "Australia/Perth",
    44: "Australia/Perth",
    45: "Australia/Eucla",
    62: "Pacific/Norfolk",
}

# grid origins that are wrong in some files: (radar id, lat, lon) as written in the
# file -> the true (lat, lon) used to draw the basemap
ORIGIN_CORRECTIONS = {
    # Perth Airport, longitude 1 degree out in operational files of January 2021
    (26, -31.9273, 114.9756): (-31.9273, 115.9756),
}

GLYPH_WIDTH, GLYPH_HEIGHT = 9, 20  # pixels, one caption character
MAX_NAME_LENGTH = 28  # characters that fit in the caption


def _read_projection(zip_fname):
    """
    Albers origin and standard parallels of the first grid in a daily zip, or None
    if the grid is not one of the supported sizes.
    """
    with zipfile.ZipFile(zip_fname) as archive:
        member = sorted(m for m in archive.namelist() if m.endswith(".nc"))[0]
        nc_bytes = archive.read(member)
    with netCDF4.Dataset("memory.nc", memory=nc_bytes) as ds:
        if len(ds["x"]) not in GRID_SIZES:
            return None
        proj = ds["proj"]
        return (
            round(float(proj.latitude_of_projection_origin), 4),
            round(float(proj.longitude_of_central_meridian), 4),
            [float(p) for p in proj.standard_parallel],
        )


def _scan_radar(radar_id):
    """
    First available date and distinct grid locations of one radar, found from the
    first and last daily zip of each year in each source. The locations are
    ordered by the latest date they were seen, so the current one is last.
    """
    first_date = None  # YYYYMMDD
    origins = {}  # (lat, lon) -> (latest date seen, standard parallels)
    for pattern in SOURCE_PATTERNS:
        zip_fnames = sorted(glob.glob(pattern.format(radar_id=radar_id)))

        # group by the year folder encoded in each file name
        years = {}
        for zip_fname in zip_fnames:
            date = os.path.basename(zip_fname).split("_")[1][:8]
            years.setdefault(date[:4], []).append(zip_fname)
            first_date = min(date, first_date or date)

        for year_fnames in years.values():
            for zip_fname in (year_fnames[0], year_fnames[-1]):
                try:
                    projection = _read_projection(zip_fname)
                except (OSError, IndexError, zipfile.BadZipFile) as error:
                    warnings.warn(f"could not read {zip_fname}: {error}")
                    continue
                if projection is not None:
                    date = os.path.basename(zip_fname).split("_")[1][:8]
                    latest = max(date, origins.get(projection[:2], (date,))[0])
                    origins[projection[:2]] = (latest, projection[2])
    ordered = sorted(origins.items(), key=lambda item: item[1][0])
    return first_date, {origin: seen[1] for origin, seen in ordered}


def _describe_site(radar_id, lat, lon, site_rows):
    """
    Display name and time zone of the site list entry closest to a grid location.
    """
    rows = [r for r in site_rows if int(r["id"]) == radar_id]
    if not rows:
        warnings.warn(f"radar {radar_id} is missing from the site list")
        return f"Radar {radar_id}", "UTC"
    distance = [
        np.hypot(float(r["site_lat"]) - lat, float(r["site_lon"]) - lon) for r in rows
    ]
    row = rows[int(np.argmin(distance))]

    # long names keep only the bracketed locality so that the caption fits
    name = row["location"]
    if name.isupper():
        name = name.title()  # a few entries are listed in capitals
    if len(name) > MAX_NAME_LENGTH and "(" in name:
        name = name.split("(")[1].rstrip(")")
    timezone = RADAR_TIMEZONES.get(radar_id, STATE_TIMEZONES[row["state"]])
    return name, timezone


def _glyph_atlas():
    """
    Strip of the printable ASCII characters in the caption font, black on white.
    """
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    font = ImageFont.truetype(os.path.join(font_dir, "DejaVuSansMono.ttf"), 15)
    characters = [chr(code) for code in range(32, 127)]
    atlas = Image.new("RGB", (GLYPH_WIDTH * len(characters), GLYPH_HEIGHT), "white")
    for char_idx, character in enumerate(characters):
        # draw into a separate cell so that no glyph can spill into its neighbour
        cell = Image.new("RGB", (GLYPH_WIDTH, GLYPH_HEIGHT), "white")
        draw = ImageDraw.Draw(cell)
        draw.fontmode = "1"
        draw.text((0, GLYPH_HEIGHT // 2), character, font=font, fill="black", anchor="lm")
        atlas.paste(cell, (char_idx * GLYPH_WIDTH, 0))
    return atlas


def _write_index(index_fname, radars):
    """
    Write radars.json, replacing it in one step so the page never reads half a file.
    """
    # styling constants shared with the browser, so they are defined only once
    index = {
        "ranges_km": list(build_basemap.RING_RADII_KM),
        "dbz_levels": list(preview.DBZ_LEVELS),
        "dbz_rgb": [list(rgb) for rgb in preview.DBZ_RGB],
        "glyph": {"first_code": 32, "width": GLYPH_WIDTH, "height": GLYPH_HEIGHT},
        "radars": sorted(radars.values(), key=lambda radar: radar["id"]),
    }
    with open(index_fname + ".part", "w") as f:
        json.dump(index, f, indent=1)
    os.replace(index_fname + ".part", index_fname)


def main(out_dir, radar_ids=None, rescan=False):
    """
    Write all static assets of the web page. radars.json is updated after every
    radar and listed radars are not repeated, so an interrupted run can be resumed.

    Parameters
    ----------
    out_dir : str
        Asset folder of the web page.
    radar_ids : list of int, optional
        Radars to include; default is every radar in either source.
    rescan : bool
        Scan radars again even if radars.json already lists them, e.g. after a move.
    """
    map_dir = os.path.join(out_dir, "maps")
    os.makedirs(map_dir, exist_ok=True)

    with open(SITE_LIST_FNAME, newline="") as f:
        site_rows = list(csv.DictReader(f))

    # every numbered radar folder in either source
    if radar_ids is None:
        radar_ids = set()
        for pattern in SOURCE_PATTERNS:
            root = pattern.split("/{radar_id}")[0]
            radar_ids.update(int(d) for d in os.listdir(root) if d.isdigit())

    # page assets that do not depend on the radar, written first so the page can run
    preview._legend(512).save(os.path.join(out_dir, "legend.png"), optimize=True)
    _glyph_atlas().save(os.path.join(out_dir, "glyphs.png"), optimize=True)

    # radars already finished by an earlier run, keyed by radar id
    index_fname = os.path.join(out_dir, "radars.json")
    radars = {}
    if os.path.exists(index_fname):
        with open(index_fname) as f:
            radars = {radar["id"]: radar for radar in json.load(f)["radars"]}

    for radar_id in sorted(radar_ids):
        if radar_id in radars and not rescan:
            continue
        first_date, origins = _scan_radar(radar_id)
        if not origins:
            warnings.warn(f"radar {radar_id} has no supported grids, skipped")
            continue

        sites = []
        for (lat, lon), standard_parallels in origins.items():
            # the page matches on the origin in the file, but the map uses the true one
            map_lat, map_lon = ORIGIN_CORRECTIONS.get((radar_id, lat, lon), (lat, lon))
            standard_parallels = origins.get((map_lat, map_lon), standard_parallels)
            key = f"{radar_id}_{-map_lat:.4f}S_{map_lon:.4f}E"
            name, timezone = _describe_site(radar_id, map_lat, map_lon, site_rows)
            sites.append({"key": key, "lat": lat, "lon": lon, "name": name, "timezone": timezone})
            for range_km in build_basemap.RING_RADII_KM:
                bg_fname = os.path.join(map_dir, f"{key}_{range_km}_bg.png")
                ov_fname = os.path.join(map_dir, f"{key}_{range_km}_ov.png")
                if os.path.exists(bg_fname) and os.path.exists(ov_fname):
                    continue
                background, overlay = build_basemap.main(
                    map_lat,
                    map_lon,
                    standard_parallels,
                    range_km,
                )
                background.save(bg_fname, optimize=True)
                overlay.save(ov_fname, optimize=True)

        first = datetime.datetime.strptime(first_date, "%Y%m%d").date().isoformat()
        radars[radar_id] = {"id": radar_id, "first_date": first, "sites": sites}
        _write_index(index_fname, radars)
        print(f"radar {radar_id}: {len(sites)} location(s), from {first}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir")
    parser.add_argument("--radar_ids", type=int, nargs="+")
    parser.add_argument("--rescan", action="store_true")
    args = parser.parse_args()
    main(args.out_dir, radar_ids=args.radar_ids, rescan=args.rescan)
