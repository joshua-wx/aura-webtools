"""
Basemap layers (terrain, ocean, coastline, state borders, range rings, towns) for
single-radar images, styled on the public Bureau of Meteorology radar display.
Terrain from SRTM 3 arc-second tiles, coastline from GSHHS (Wessel and Smith 1996,
doi:10.1029/96JB00104), borders and towns from Natural Earth, both via cartopy.

Joshua Soderholm - 4 December 2026
"""

import functools
import os

import matplotlib
import numpy as np
from cartopy.io import shapereader
from PIL import Image, ImageDraw, ImageFont
from pyproj import Proj
from scipy.ndimage import map_coordinates, uniform_filter
from shapely.geometry import box

# colours sampled from the public radar display
OCEAN_RGB = (195, 217, 235)
LINE_RGB = (198, 134, 0)  # coast, borders, rings and cross
TEXT_RGB = (0, 0, 0)  # town markers and names
TERRAIN_RGB = (
    (231, 220, 189),
    (226, 203, 140),
    (221, 198, 118),
    (216, 178, 100),
    (210, 161, 85),
)
# m ASL, breaks between terrain colours, fitted to a public Melbourne 128 km image
TERRAIN_LEVELS_M = (150.0, 300.0, 500.0, 900.0)
# km, radii of the two range rings for each image range
RING_RADII_KM = {64: (25.0, 50.0), 128: (50.0, 100.0)}

SRTM_DIR = "/g/data/rq0/admin/aura_rainfields/srtm3"
SRTM_CELLS = 1200  # cells per degree in a 3 arc-second tile
SRTM_CELL_M = 90.0  # m, approximate size of one cell
# degrees (west, south, east, north), covers every radar image
REGION_BOUNDS = (105.0, -50.0, 170.0, -5.0)


def _read_elevation(lon, lat, srtm_dir):
    """
    Elevation (m ASL) at each lon/lat point, averaged to about the point spacing.
    """
    # whole degrees spanned by the requested points
    west, east = int(np.floor(lon.min())), int(np.floor(lon.max()))
    south, north = int(np.floor(lat.min())), int(np.floor(lat.max()))

    # mosaic the tiles, northern-most row first; missing tiles are open sea (0 m)
    n_lat = north - south + 1
    n_lon = east - west + 1
    mosaic = np.zeros((n_lat * SRTM_CELLS, n_lon * SRTM_CELLS), np.float32)
    for lat_idx, tile_lat in enumerate(range(north, south - 1, -1)):
        for lon_idx, tile_lon in enumerate(range(west, east + 1)):
            tile_fname = os.path.join(srtm_dir, f"S{-tile_lat:02d}E{tile_lon:03d}.hgt")
            if not os.path.exists(tile_fname):
                continue
            tile = np.fromfile(tile_fname, ">i2").reshape(SRTM_CELLS + 1, SRTM_CELLS + 1)
            tile = np.where(tile < -100, 0, tile)  # set voids to sea level
            rows = slice(lat_idx * SRTM_CELLS, (lat_idx + 1) * SRTM_CELLS)
            cols = slice(lon_idx * SRTM_CELLS, (lon_idx + 1) * SRTM_CELLS)
            mosaic[rows, cols] = tile[:SRTM_CELLS, :SRTM_CELLS]

    # average over roughly one image pixel to avoid speckled terrain
    pixel_m = abs(lat[1, 0] - lat[0, 0]) * 111000.0
    n_smooth = max(1, int(round(pixel_m / SRTM_CELL_M)))
    mosaic = uniform_filter(mosaic, n_smooth)

    # bilinear sample at the requested points
    row = (north + 1 - lat) * SRTM_CELLS
    col = (lon - west) * SRTM_CELLS
    return map_coordinates(mosaic, [row, col], order=1)


@functools.lru_cache(maxsize=None)
def _load_gshhs(coast_scale, level):
    """
    GSHHS polygons of one level near Australia, read once as the full set is slow.
    """
    coast_fname = shapereader.gshhs(coast_scale, level)
    region = box(*REGION_BOUNDS)
    geometries = shapereader.Reader(coast_fname).geometries()
    return tuple(g for g in geometries if g.intersects(region))


@functools.lru_cache(maxsize=None)
def _load_natural_earth(name):
    """
    Australian records of a Natural Earth 10 m cultural layer, read once.
    """
    layer_fname = shapereader.natural_earth("10m", "cultural", name)
    records = shapereader.Reader(layer_fname).records()

    # the attribute is upper case in some layers and lower case in others
    return tuple(
        r
        for r in records
        if r.attributes.get("ADM0_A3", r.attributes.get("adm0_a3")) == "AUS"
    )


def _clipped_parts(geometries, bounds):
    """
    Single-part pieces of each geometry that fall inside the lon/lat bounds.
    """
    window = box(*bounds)
    parts = []
    for geometry in geometries:
        if not geometry.intersects(window):
            continue
        clipped = geometry.intersection(window)
        parts.extend(getattr(clipped, "geoms", [clipped]))
    return parts


def _to_pixels(coords, proj, range_km, size):
    """
    Convert a sequence of (lon, lat) pairs to a list of (col, row) image pixels.
    """
    lon, lat = np.array(coords)[:, :2].T
    x, y = proj(lon, lat)
    px_per_km = size / (2.0 * range_km)
    col = (x / 1000.0 + range_km) * px_per_km
    row = (range_km - y / 1000.0) * px_per_km
    return list(zip(col.tolist(), row.tolist()))


def _draw_towns(draw, proj, bounds, range_km, size, font):
    """
    Draw a square marker and name for each Natural Earth town inside the image.
    """
    window = box(*bounds)
    towns = [
        r
        for r in _load_natural_earth("populated_places")
        if r.geometry.intersects(window)
    ]

    # most important towns first, so they win any label collisions
    towns.sort(key=lambda r: (r.attributes["SCALERANK"], -r.attributes["POP_MAX"]))

    taken = []  # list (dim: label) of (left, top, right, bottom) boxes in pixels
    for town in towns:
        name = town.attributes["NAME"]
        col, row = _to_pixels(town.geometry.coords, proj, range_km, size)[0]
        col, row = int(col), int(row)
        if not (2 <= col < size - 2 and 2 <= row < size - 2):
            continue
        width = int(draw.textlength(name, font=font))

        # try the name right, left, above then below the marker
        positions = (
            (col + 5, row - 7),
            (col - width - 5, row - 7),
            (col - width // 2, row - 16),
            (col - width // 2, row + 3),
        )
        for left, top in positions:
            label = (left, top, left + width, top + 13)
            inside = left >= 0 and top >= 0 and label[2] < size and label[3] < size
            clear = all(
                label[2] < t[0] or label[0] > t[2] or label[3] < t[1] or label[1] > t[3]
                for t in taken
            )
            if inside and clear:
                draw.rectangle((col - 2, row - 2, col + 1, row + 1), fill=TEXT_RGB)
                draw.text((left, top), name, font=font, fill=TEXT_RGB)
                taken.append(label)
                break


def main(
    radar_lat,
    radar_lon,
    standard_parallels,
    range_km,
    size=512,
    srtm_dir=SRTM_DIR,
    coast_scale="f",
    font_size=11,
):
    """
    Build the background and overlay layers of a radar basemap, on the Albers
    equal area grid used by the ground reflectivity files.

    Parameters
    ----------
    radar_lat, radar_lon : float
        Projection origin, i.e. the radar location (degrees).
    standard_parallels : array_like
        The two Albers standard parallels (degrees).
    range_km : int
        Distance from the radar to the image edge (km), 64 or 128.
    size : int
        Width and height of the image (pixels).
    srtm_dir : str
        Folder of SRTM 3 arc-second .hgt tiles.
    coast_scale : str
        GSHHS resolution, one of "c", "l", "i", "h", "f".
    font_size : int
        Town name font size (pixels).

    Returns
    -------
    background : PIL.Image.Image
        RGB terrain and water, drawn beneath the radar echoes.
    overlay : PIL.Image.Image
        RGBA coastline, borders, rings, cross and towns, drawn above the echoes.
    """
    if range_km not in RING_RADII_KM:
        raise ValueError(f"range_km must be one of {list(RING_RADII_KM)}, got {range_km}")

    proj = Proj(
        proj="aea",
        lat_1=standard_parallels[0],
        lat_2=standard_parallels[1],
        lat_0=radar_lat,
        lon_0=radar_lon,
        ellps="WGS84",
    )

    # lon/lat of every pixel centre
    km_per_px = 2.0 * range_km / size
    offset_km = (np.arange(size) + 0.5) * km_per_px - range_km
    x_km, y_km = np.meshgrid(offset_km, -offset_km)  # row 0 is the northern edge
    lon, lat = proj(x_km * 1000.0, y_km * 1000.0, inverse=True)

    # window a little larger than the image, so clipping edges are never visible
    bounds = (lon.min() - 0.2, lat.min() - 0.2, lon.max() + 0.2, lat.max() + 0.2)

    # paint land (1), then lakes (2), then islands in lakes (3)
    land_mask = Image.new("1", (size, size), 0)
    mask_draw = ImageDraw.Draw(land_mask)
    shorelines = []  # list (dim: polygon) of pixel coordinate lists
    for level, is_land in ((1, 1), (2, 0), (3, 1)):
        for part in _clipped_parts(_load_gshhs(coast_scale, level), bounds):
            if part.geom_type != "Polygon":
                continue
            pixels = _to_pixels(part.exterior.coords, proj, range_km, size)
            mask_draw.polygon(pixels, fill=is_land)
            shorelines.append(pixels)

    # colour the land by elevation band and the water blue
    elevation = _read_elevation(lon, lat, srtm_dir)
    band_idx = np.searchsorted(TERRAIN_LEVELS_M, elevation)
    rgb = np.array(TERRAIN_RGB, np.uint8)[band_idx]
    rgb[~np.array(land_mask)] = OCEAN_RGB
    background = Image.fromarray(rgb)

    # line work, without anti-aliasing to match the public display
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.fontmode = "1"
    for pixels in shorelines:
        draw.line(pixels + pixels[:1], fill=LINE_RGB, width=1)

    # state borders
    borders = [r.geometry for r in _load_natural_earth("admin_1_states_provinces_lines")]
    for part in _clipped_parts(borders, bounds):
        if part.geom_type == "LineString":
            pixels = _to_pixels(part.coords, proj, range_km, size)
            draw.line(pixels, fill=LINE_RGB, width=1)

    # range rings and cross centred on the radar
    centre = size // 2
    for radius_km in RING_RADII_KM[range_km]:
        radius = int(round(radius_km / km_per_px))
        ring = (centre - radius, centre - radius, centre + radius, centre + radius)
        draw.ellipse(ring, outline=LINE_RGB, width=1)
    draw.line((centre, 0, centre, size), fill=LINE_RGB, width=1)
    draw.line((0, centre, size, centre), fill=LINE_RGB, width=1)

    # town markers and names
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    font = ImageFont.truetype(os.path.join(font_dir, "DejaVuSans.ttf"), font_size)
    _draw_towns(draw, proj, bounds, range_km, size, font)

    return background, overlay
