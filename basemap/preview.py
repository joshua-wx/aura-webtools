"""
Composite one ground reflectivity grid over the basemap, for reviewing the styling
before it is reproduced in the web page.

Joshua Soderholm - 4 December 2026
"""

import argparse
import datetime
import os
import zipfile

import matplotlib
import netCDF4
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import build_basemap

# dBZ, lower bound of each colour class on the public display
DBZ_LEVELS = (12.0, 23.0, 28.0, 31.0, 34.0, 37.0, 40.0, 43.0, 46.0, 49.0, 52.0, 55.0, 58.0, 61.0, 64.0)
DBZ_RGB = (
    (245, 245, 255),
    (180, 180, 255),
    (120, 120, 255),
    (20, 20, 255),
    (0, 216, 195),
    (0, 150, 144),
    (0, 102, 102),
    (255, 255, 0),
    (255, 200, 0),
    (255, 150, 0),
    (255, 100, 0),
    (255, 0, 0),
    (200, 0, 0),
    (120, 0, 0),
    (40, 0, 0),
)
LEGEND_HEIGHT = 56  # pixels, strip beneath the map


def _echo_layer(dbz, x_km, range_km, size):
    """
    RGBA image of reflectivity (dBZ, north at the top) cropped to +/- range_km.
    """
    # nearest grid cell to each image pixel (the grid is square and centred)
    km_per_px = 2.0 * range_km / size
    offset_km = (np.arange(size) + 0.5) * km_per_px - range_km
    spacing_km = x_km[1] - x_km[0]
    cell_idx = np.floor((offset_km - x_km[0]) / spacing_km + 0.5).astype(int)
    valid = (cell_idx >= 0) & (cell_idx < len(x_km))

    cropped = np.full((size, size), np.nan)
    rows, cols = np.ix_(valid, valid)
    cropped[rows, cols] = dbz[cell_idx[rows], cell_idx[cols]]

    # classify; anything below the first level (or missing) stays transparent
    echo = np.nan_to_num(cropped, nan=-999.0)
    class_idx = np.searchsorted(DBZ_LEVELS, echo, side="right") - 1
    rgba = np.zeros((size, size, 4), np.uint8)
    wet = class_idx >= 0
    rgba[wet, :3] = np.array(DBZ_RGB, np.uint8)[class_idx[wet]]
    rgba[wet, 3] = 255
    return Image.fromarray(rgba)


def _legend(size):
    """
    Colour bar with the Light / Moderate / Heavy labels and data attribution.
    """
    legend = Image.new("RGB", (size, LEGEND_HEIGHT), "white")
    draw = ImageDraw.Draw(legend)
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    label_font = ImageFont.truetype(os.path.join(font_dir, "DejaVuSans-Bold.ttf"), 13)
    small_font = ImageFont.truetype(os.path.join(font_dir, "DejaVuSans.ttf"), 9)

    width = 26  # pixels per colour swatch
    left = (size - width * len(DBZ_RGB)) // 2
    for class_idx, rgb in enumerate(DBZ_RGB):
        x0 = left + class_idx * width
        draw.rectangle((x0, 3, x0 + width, 21), fill=rgb, outline="black")

    for text, position in (("Light", 0.16), ("Moderate", 0.5), ("Heavy", 0.82)):
        x = left + position * width * len(DBZ_RGB)
        draw.text((x, 32), text, font=label_font, fill=(150, 150, 150), anchor="mm")
    note = "Data: AURA (CC BY-NC 4.0). Not an official Bureau of Meteorology product."
    draw.text((size / 2, 49), note, font=small_font, fill=(110, 110, 110), anchor="mm")
    return legend


def main(nc_bytes, radar_name, range_km, size=512):
    """
    Render one ground reflectivity netCDF file as a public-style radar image.

    Parameters
    ----------
    nc_bytes : bytes
        Contents of a gndrefl netCDF file.
    radar_name : str
        Name shown in the caption.
    range_km : int
        Distance from the radar to the image edge (km), 64 or 128.
    size : int
        Width and height of the map (pixels).

    Returns
    -------
    image : PIL.Image.Image
        RGB map with caption and legend.
    """
    with netCDF4.Dataset("memory", memory=nc_bytes) as ds:
        dbz = np.ma.filled(ds["reflectivity"][:].astype(float), np.nan)
        x_km = ds["x"][:].data
        y_km = ds["y"][:].data
        proj = ds["proj"]
        radar_lat = float(proj.latitude_of_projection_origin)
        radar_lon = float(proj.longitude_of_central_meridian)
        standard_parallels = proj.standard_parallel
        valid_time = int(ds["valid_time"][...])

    # put north at the top
    if y_km[0] < y_km[-1]:
        dbz = dbz[::-1]

    background, overlay = build_basemap.main(
        radar_lat,
        radar_lon,
        standard_parallels,
        range_km,
        size=size,
    )
    image = background.convert("RGBA")
    image.alpha_composite(_echo_layer(dbz, x_km, range_km, size))
    image.alpha_composite(overlay)

    # caption along the bottom of the map, always labelled UTC
    time = datetime.datetime.fromtimestamp(valid_time, datetime.timezone.utc)
    caption = f"{radar_name} {time:%d/%m/%Y %H:%M} UTC {range_km}km"
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    font = ImageFont.truetype(os.path.join(font_dir, "DejaVuSansMono.ttf"), 15)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    draw.rectangle((0, size - 20, size, size), fill=(255, 255, 255, 255))
    draw.text((size / 2, size - 10), caption, font=font, fill="black", anchor="mm")

    framed = Image.new("RGB", (size, size + LEGEND_HEIGHT), "white")
    framed.paste(image.convert("RGB"), (0, 0))
    framed.paste(_legend(size), (0, size))
    return framed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_fname", help="daily gndrefl zip")
    parser.add_argument("radar_name")
    parser.add_argument("out_dir")
    parser.add_argument("--time", help="HHMMSS (UTC); default is the rainiest scan")
    args = parser.parse_args()

    with zipfile.ZipFile(args.zip_fname) as archive:
        # operational zips also carry a "_file_list" entry, so keep the grids only
        members = sorted(m for m in archive.namelist() if m.endswith(".nc"))
        if args.time:
            member = [m for m in members if f"_{args.time}." in m][0]
        else:
            # compressed size is a cheap proxy for how much echo a scan holds
            member = max(members, key=lambda m: archive.getinfo(m).file_size)
        nc_bytes = archive.read(member)

    os.makedirs(args.out_dir, exist_ok=True)
    for range_km in (64, 128):
        image = main(nc_bytes, args.radar_name, range_km)
        out_fname = os.path.join(args.out_dir, f"{args.radar_name}_{range_km}km.png")
        image.save(out_fname)
        print("wrote", out_fname, "from", member)
