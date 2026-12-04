// Pixel operations that reproduce basemap/preview.py in the browser: terrain, echoes,
// line work and caption. Pure functions on RGBA arrays.
// Joshua Soderholm - 4 December 2026

export const MAP_SIZE = 512; // pixels, width and height of the map
const CAPTION_HEIGHT = 20; // pixels, white strip along the bottom of the map

// colour class of every pixel of the grid that falls inside +/- rangeKm
function drawEcho(map, grid, rangeKm, config) {
  const kmPerPixel = (2.0 * rangeKm) / MAP_SIZE;

  // nearest grid cell to each image column (the grid is square and centred)
  const cellIdx = new Int32Array(MAP_SIZE);
  for (let i = 0; i < MAP_SIZE; i++) {
    const offsetKm = (i + 0.5) * kmPerPixel - rangeKm;
    cellIdx[i] = Math.floor((offsetKm - grid.x0) / grid.spacing + 0.5);
  }

  for (let row = 0; row < MAP_SIZE; row++) {
    const northIdx = cellIdx[row]; // cell counted from the northern edge
    if (northIdx < 0 || northIdx >= grid.nCells) {
      continue;
    }
    const yIdx = grid.yAscending ? grid.nCells - 1 - northIdx : northIdx;
    for (let col = 0; col < MAP_SIZE; col++) {
      const xIdx = cellIdx[col];
      if (xIdx < 0 || xIdx >= grid.nCells) {
        continue;
      }
      const raw = grid.raw[yIdx * grid.nCells + xIdx];
      if (raw === grid.fill) {
        continue;
      }
      const dbz = raw * grid.scale + grid.offset;

      // index of the highest level reached; below the first level nothing is drawn
      let classIdx = -1;
      while (classIdx + 1 < config.dbz_levels.length && dbz >= config.dbz_levels[classIdx + 1]) {
        classIdx++;
      }
      if (classIdx >= 0) {
        const pixel = (row * MAP_SIZE + col) * 4;
        map.set(config.dbz_rgb[classIdx], pixel);
      }
    }
  }
}

// copy the opaque pixels of the line work and town layer over the map
function drawOverlay(map, overlay) {
  for (let pixel = 0; pixel < map.length; pixel += 4) {
    if (overlay[pixel + 3] > 0) {
      map[pixel] = overlay[pixel];
      map[pixel + 1] = overlay[pixel + 1];
      map[pixel + 2] = overlay[pixel + 2];
    }
  }
}

// centred text on a white strip, copied glyph by glyph so it is never anti-aliased
function drawCaption(map, text, glyphs, config) {
  const { first_code: firstCode, width, height } = config.glyph;
  const top = MAP_SIZE - CAPTION_HEIGHT;
  map.fill(255, top * MAP_SIZE * 4);

  const left = Math.floor((MAP_SIZE - text.length * width) / 2);
  for (let charIdx = 0; charIdx < text.length; charIdx++) {
    const glyphLeft = (text.charCodeAt(charIdx) - firstCode) * width;
    for (let dy = 0; dy < height; dy++) {
      for (let dx = 0; dx < width; dx++) {
        const col = left + charIdx * width + dx;
        const source = (dy * glyphs.width + glyphLeft + dx) * 4;
        const isInk = glyphs.data[source] < 128;
        if (isInk && col >= 0 && col < MAP_SIZE) {
          const pixel = ((top + dy) * MAP_SIZE + col) * 4;
          map.fill(0, pixel, pixel + 3);
        }
      }
    }
  }
}

// "13/10/2022 09:05 UTC" and "20221013_090500" from seconds since 1970
export function formatTime(validTime) {
  const iso = new Date(validTime * 1000).toISOString();
  const [year, month, day] = iso.slice(0, 10).split("-");
  return {
    caption: `${day}/${month}/${year} ${iso.slice(11, 16)} UTC`,
    stamp: `${year}${month}${day}_${iso.slice(11, 19).replaceAll(":", "")}`,
  };
}

// RGBA map (MAP_SIZE x MAP_SIZE) of one grid
export function renderMap({ grid, rangeKm, background, overlay, glyphs, caption, config }) {
  const map = new Uint8ClampedArray(background.data); // copy, the basemap is reused
  drawEcho(map, grid, rangeKm, config);
  drawOverlay(map, overlay.data);
  drawCaption(map, caption, glyphs, config);
  return map;
}
