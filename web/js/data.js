// Streams a daily ground reflectivity zip from NCI THREDDS and decodes its grids.
// Joshua Soderholm - 4 December 2026

import { Unzip, UnzipInflate } from "../vendor/fflate/browser.js";
import h5wasm from "../vendor/h5wasm/hdf5_hl.js";

const THREDDS_URL = "https://thredds.nci.org.au/thredds/fileServer/rq0";

// sources in order of priority: the historical archive, then the operational copy
const SOURCES = [
  {
    name: "historical archive",
    url: (radarId, year, ymd) =>
      `${THREDDS_URL}/hist_gndrefl/v2026/${radarId}/${year}/${radarId}_${ymd}.gndrefl.zip`,
  },
  {
    name: "operational archive",
    url: (radarId, year, ymd) =>
      `${THREDDS_URL}/rainfields3/${radarId}/${year}/gndrefl/${radarId}_${ymd}.gndrefl.zip`,
  },
];

// attributes arrive either as a scalar or as a one element array
function first(value) {
  return ArrayBuffer.isView(value) || Array.isArray(value) ? value[0] : value;
}

// decode one netCDF4 file (as bytes) into the arrays and numbers needed to draw it
export async function readGrid(bytes) {
  const { FS } = await h5wasm.ready;
  FS.writeFile("grid.nc", bytes);
  const file = new h5wasm.File("grid.nc", "r");
  try {
    const reflectivity = file.get("reflectivity");
    const proj = file.get("proj").attrs;
    const x = file.get("x").value; // km, cell centres east of the radar
    const y = file.get("y").value; // km, cell centres north of the radar
    return {
      raw: reflectivity.value, // packed dBZ, row major (y, x)
      scale: Number(first(reflectivity.attrs.scale_factor.value)),
      offset: Number(first(reflectivity.attrs.add_offset.value)),
      fill: Number(first(reflectivity.attrs._FillValue.value)),
      nCells: x.length,
      x0: x[0],
      spacing: x[1] - x[0],
      yAscending: y[0] < y[y.length - 1],
      lat: Number(first(proj.latitude_of_projection_origin.value)),
      lon: Number(first(proj.longitude_of_central_meridian.value)),
      validTime: Number(first(file.get("valid_time").value)), // s since 1970, UTC
    };
  } finally {
    file.close();
    FS.unlink("grid.nc");
  }
}

// request the day from each source in turn; null if neither holds it
async function openDay(radarId, date, signal) {
  const ymd = date.replaceAll("-", "");
  const year = ymd.slice(0, 4);
  for (const source of SOURCES) {
    const response = await fetch(source.url(radarId, year, ymd), { signal });
    if (response.ok) {
      return { response, source: source.name };
    }
    if (response.status !== 404) {
      throw new Error(`NCI THREDDS returned status ${response.status}`);
    }
  }
  return null;
}

// download one day and hand each grid to onGrid as soon as it has been unzipped
export async function streamDay({ radarId, date, signal, onGrid, onProgress }) {
  const day = await openDay(radarId, date, signal);
  if (day === null) {
    return null;
  }

  // netCDF members completed by the unzipper but not yet decoded
  const queue = [];
  const unzipper = new Unzip((member) => {
    if (!member.name.endsWith(".nc")) {
      return; // operational zips also carry a "_file_list" entry
    }
    const chunks = [];
    member.ondata = (error, chunk, final) => {
      if (error) {
        throw error;
      }
      chunks.push(chunk);
      if (final) {
        queue.push({ name: member.name, chunks });
      }
    };
    member.start();
  });
  unzipper.register(UnzipInflate);

  let nBytes = 0; // compressed bytes received
  let nBad = 0; // members that could not be decoded
  const reader = day.response.body.getReader();
  let done = false;
  while (!done) {
    const read = await reader.read();
    done = read.done;
    const chunk = done ? new Uint8Array(0) : read.value;
    nBytes += chunk.length;
    unzipper.push(chunk, done);

    // decode and draw whatever completed in this chunk
    while (queue.length > 0) {
      signal.throwIfAborted();
      const member = queue.shift();
      try {
        const bytes = new Uint8Array(await new Blob(member.chunks).arrayBuffer());
        await onGrid(await readGrid(bytes));
      } catch (error) {
        console.warn(`skipped ${member.name}`, error);
        nBad += 1;
      }
    }
    onProgress({ nBytes, source: day.source });
  }
  return { source: day.source, nBytes, nBad };
}
