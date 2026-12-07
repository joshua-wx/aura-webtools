// User interface: request form, progressive loading, animation and zip download.
// Joshua Soderholm - 4 December 2026

import { zipSync } from "../vendor/fflate/browser.js";
import { streamDay } from "./data.js";
import { MAP_SIZE, formatTime, renderMap } from "./render.js";

const SITE_TOLERANCE_DEG = 0.001; // match between a grid origin and a basemap
const DATA_DELAY_DAYS = 2; // the operational copy runs 48 hours behind
const SECONDS_PER_DAY = 86400;

const element = (id) => document.getElementById(id);
const screen = element("screen");

// state carried between events
let config; // contents of assets/radars.json
let glyphs; // ImageData of the caption characters
let legend; // ImageBitmap shown beneath every map
let frames = []; // list (dim: scan, time ordered) of {time, name, label, png}
let frameIdx = 0; // scan on screen
let request = null; // AbortController of the load in progress
let playTimer = null; // timeout handle while the animation runs
let loaded = null; // {radarId, date, rangeKm} of the frames held
const basemaps = new Map(); // "site key_range" -> promise of {background, overlay}

// fetch an image without any colour management, so pixel values are exact
async function loadBitmap(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`missing page asset ${url}`);
  }
  return createImageBitmap(await response.blob(), { colorSpaceConversion: "none" });
}

async function loadPixels(url) {
  const bitmap = await loadBitmap(url);
  const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
  const context = canvas.getContext("2d");
  context.drawImage(bitmap, 0, 0);
  return context.getImageData(0, 0, bitmap.width, bitmap.height);
}

function loadBasemap(siteKey, rangeKm) {
  const name = `${siteKey}_${rangeKm}`;
  if (!basemaps.has(name)) {
    const layers = Promise.all([
      loadPixels(`assets/maps/${name}_bg.png`),
      loadPixels(`assets/maps/${name}_ov.png`),
    ]).then(([background, overlay]) => ({ background, overlay }));
    basemaps.set(name, layers);
  }
  return basemaps.get(name);
}

function selectedRadar() {
  return config.radars.find((radar) => radar.id === Number(element("radar").value));
}

// show which local times the chosen UTC day covers
function showLocalWindow(timezone = selectedRadar().sites.at(-1).timezone) {
  const date = element("date").value;
  const note = element("local-window");
  if (!date) {
    note.textContent = "";
    return;
  }
  const format = new Intl.DateTimeFormat("en-AU", {
    timeZone: timezone,
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZoneName: "short",
  });
  const start = new Date(`${date}T00:00:00Z`);
  const end = new Date(start.getTime() + 24 * 3600 * 1000);
  note.textContent =
    `The UTC day ${date} covers ${format.format(start)} to ${format.format(end)} ` +
    `local time (${timezone}).`;
}

async function showFrame(idx) {
  if (frames.length === 0) {
    return;
  }
  frameIdx = (idx + frames.length) % frames.length; // wrap around both ends
  const frame = frames[frameIdx];
  const bitmap = await createImageBitmap(frame.png);
  screen.getContext("2d").drawImage(bitmap, 0, 0);
  bitmap.close();
  element("slider").value = frameIdx;
  element("frame-label").textContent = `${frame.label}  (${frameIdx + 1} of ${frames.length})`;
}

function stopPlaying() {
  clearTimeout(playTimer);
  playTimer = null;
  element("play").textContent = "Play";
}

async function playStep() {
  await showFrame(frameIdx + 1);
  if (playTimer !== null) {
    playTimer = setTimeout(playStep, Number(element("speed").value));
  }
}

function togglePlay() {
  if (playTimer !== null) {
    stopPlaying();
    return;
  }
  element("play").textContent = "Pause";
  playTimer = setTimeout(playStep, Number(element("speed").value));
}

// draw one grid, store it as a PNG and keep the frame list in time order
async function addFrame(grid, radar, rangeKm) {
  const site = radar.sites.find(
    (s) =>
      Math.abs(s.lat - grid.lat) < SITE_TOLERANCE_DEG &&
      Math.abs(s.lon - grid.lon) < SITE_TOLERANCE_DEG,
  );
  if (!site) {
    throw new Error(`no basemap for a radar at ${grid.lat}, ${grid.lon}`);
  }
  const { background, overlay } = await loadBasemap(site.key, rangeKm);
  if (frames.length === 0) {
    showLocalWindow(site.timezone); // the radar may have been elsewhere on this date
  }

  const time = formatTime(grid.validTime);
  const caption = `${site.name} ${time.caption} ${rangeKm}km`;
  const map = renderMap({ grid, rangeKm, background, overlay, glyphs, caption, config });

  // map on top, legend beneath
  const canvas = new OffscreenCanvas(MAP_SIZE, MAP_SIZE + legend.height);
  const context = canvas.getContext("2d");
  context.putImageData(new ImageData(map, MAP_SIZE, MAP_SIZE), 0, 0);
  context.drawImage(legend, 0, MAP_SIZE);

  const frame = {
    time: grid.validTime,
    name: `${radar.id}_${time.stamp}UTC_${rangeKm}km.png`,
    label: time.caption,
    png: await canvas.convertToBlob({ type: "image/png" }),
  };

  // operational zips are not stored in time order
  let insertIdx = frames.findIndex((other) => other.time > frame.time);
  if (insertIdx === -1) {
    insertIdx = frames.length;
  }
  frames.splice(insertIdx, 0, frame);
  updateProgress();

  element("slider").max = frames.length - 1;
  element("viewer").hidden = false;
  if (frames.length === 1) {
    await showFrame(0);
  } else {
    if (insertIdx <= frameIdx) {
      frameIdx += 1; // stay on the scan the user is looking at
    }
    element("slider").value = frameIdx;
    element("frame-label").textContent =
      `${frames[frameIdx].label}  (${frameIdx + 1} of ${frames.length})`;
  }
}

// scans a full day should hold, from the smallest gap between the scans so far
// (a missing scan only widens a gap); null until two scans have arrived
function expectedScans() {
  let smallestGap = Infinity; // s
  for (let i = 1; i < frames.length; i++) {
    const gap = frames[i].time - frames[i - 1].time;
    if (gap > 0) {
      smallestGap = Math.min(smallestGap, gap);
    }
  }
  if (!Number.isFinite(smallestGap)) {
    return null;
  }
  return Math.max(Math.round(SECONDS_PER_DAY / smallestGap), frames.length);
}

// fill the bar with the share of expected scans loaded, or animate it while unknown
function updateProgress() {
  const bar = element("progress");
  const expected = expectedScans();
  if (expected === null) {
    bar.removeAttribute("value");
  } else {
    bar.value = Math.min(frames.length / expected, 0.99); // full only once finished
  }
}

async function loadDay(event) {
  event.preventDefault();
  request?.abort();
  const controller = new AbortController();
  request = controller;

  const radar = selectedRadar();
  const date = element("date").value;
  const rangeKm = Number(new FormData(element("request")).get("range"));

  // clear the previous request
  stopPlaying();
  frames = [];
  frameIdx = 0;
  loaded = { radarId: radar.id, date, rangeKm };
  element("viewer").hidden = true;
  element("download").disabled = true;
  element("cancel").hidden = false;
  const status = element("status");
  status.textContent = "Contacting NCI…";
  element("progress").removeAttribute("value"); // animated until the total is known
  element("progress").hidden = false;

  try {
    const result = await streamDay({
      radarId: radar.id,
      date,
      signal: controller.signal,
      onGrid: (grid) => addFrame(grid, radar, rangeKm),
      onProgress: ({ nBytes, source }) => {
        const expected = expectedScans();
        const scans = expected === null ? `${frames.length} scans` : `${frames.length} of about ${expected} scans`;
        status.textContent =
          `Loading from the ${source}: ${scans} (${(nBytes / 1e6).toFixed(0)} MB downloaded)…`;
      },
    });
    if (result === null) {
      element("progress").hidden = true;
      status.textContent = `No data for radar ${radar.id} on ${date} (UTC). Try another date.`;
    } else if (frames.length === 0) {
      element("progress").hidden = true;
      status.textContent = `The file for ${date} (UTC) held no readable images.`;
    } else {
      element("progress").value = 1; // finished, whatever the estimate said
      const skipped = result.nBad > 0 ? ` ${result.nBad} unreadable scans were skipped.` : "";
      status.textContent = `Loaded ${frames.length} images from the ${result.source}.${skipped}`;
    }
  } catch (error) {
    if (controller !== request) {
      return; // replaced by a newer request, which now owns the page
    }
    if (error.name === "AbortError") {
      status.textContent = `Cancelled with ${frames.length} images loaded.`;
    } else {
      console.error(error);
      status.textContent =
        `Loading failed after ${frames.length} images (${error.message}). Please try again.`;
    }
  }
  if (controller === request) {
    element("cancel").hidden = true;
    element("download").disabled = frames.length === 0;
  }
}

async function downloadZip() {
  const files = {};
  for (const frame of frames) {
    // PNGs are already compressed, so they are only stored
    files[frame.name] = [new Uint8Array(await frame.png.arrayBuffer()), { level: 0 }];
  }
  const zip = new Blob([zipSync(files)], { type: "application/zip" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(zip);
  link.download = `radar${loaded.radarId}_${loaded.date}UTC_${loaded.rangeKm}km.zip`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

// limit the date picker to the period held for the chosen radar
function updateDateLimits() {
  const latest = new Date(Date.now() - DATA_DELAY_DAYS * 24 * 3600 * 1000);
  element("date").min = selectedRadar().first_date;
  element("date").max = latest.toISOString().slice(0, 10);
  showLocalWindow();
}

async function start() {
  const response = await fetch("assets/radars.json");
  config = await response.json();
  glyphs = await loadPixels("assets/glyphs.png");
  legend = await loadBitmap("assets/legend.png");

  // radar list, alphabetical by the name of its latest location
  for (const radar of config.radars) {
    radar.name = radar.sites.at(-1).name;
  }
  config.radars.sort((a, b) => a.name.localeCompare(b.name) || a.id - b.id);
  for (const radar of config.radars) {
    // a radar that has moved town lists each name, the current one first
    const names = [...new Set(radar.sites.map((site) => site.name).reverse())];
    element("radar").add(new Option(`${names.join(" / ")} (radar ${radar.id})`, radar.id));
  }
  element("radar").value = 2; // Melbourne
  updateDateLimits();

  element("radar").addEventListener("change", updateDateLimits);
  element("date").addEventListener("input", () => showLocalWindow());
  element("request").addEventListener("submit", loadDay);
  element("cancel").addEventListener("click", () => request.abort());
  element("play").addEventListener("click", togglePlay);
  element("previous").addEventListener("click", () => {
    stopPlaying();
    showFrame(frameIdx - 1);
  });
  element("next").addEventListener("click", () => {
    stopPlaying();
    showFrame(frameIdx + 1);
  });
  element("slider").addEventListener("input", (event) => {
    stopPlaying();
    showFrame(Number(event.target.value));
  });
  element("download").addEventListener("click", downloadZip);
}

start().catch((error) => {
  console.error(error);
  element("status").textContent = `The page failed to start: ${error.message}`;
});
