const dialog = document.querySelector("#dialog");

document.addEventListener("htmx:after:swap", (e) => {
  if (e.detail.ctx.target === dialog && !dialog.open) dialog.showModal();
  // A row marked autostart has just been saved, so the dialog has done its job.
  for (const row of document.querySelectorAll("tr[data-autostart]")) {
    delete row.dataset.autostart;
    dialog.close();
    if (!matches(row)) search.value = ""; // never hide what was just saved
    showPage(row);
    enqueue(row);
  }
  if (search) showPage();
});

document.addEventListener("click", (e) => {
  // The dialog element itself is only ever clicked on its backdrop.
  if (e.target === dialog || e.target.closest("[data-close-dialog]")) dialog.close();
  const button = e.target.closest("[data-download]");
  if (button) enqueue(button.closest("tr"));
});

dialog.addEventListener("close", () => {
  if (dialog.querySelector("[data-reload-on-close]")) location.reload();
});

document.addEventListener("click", async (e) => {
  const button = e.target.closest("[data-copy]");
  if (!button) return;
  const input = document.querySelector(button.dataset.copy);
  try {
    await navigator.clipboard.writeText(input.value);
  } catch {
    // Clipboard API needs HTTPS or localhost; fall back to a selection copy.
    input.select();
    document.execCommand("copy");
  }
  // The button holds both labels (see .copy-btn), so swapping never resizes it.
  button.classList.add("copied");
  setTimeout(() => button.classList.remove("copied"), 1500);
});

// ---- search and pages ----------------------------------------------------------
// Done here rather than on the server: every row is already on the page, and
// replacing the list would stop any download in progress.

const search = document.querySelector("#search"); // absent on the login page
const perPage = document.querySelector("#per-page");
let pageNumber = 0;

// Ignore case and accents, so "beyonce" finds "Beyoncé".
const plain = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

// Every word must appear somewhere in the row's data-search text.
function matches(row) {
  const text = plain(row.dataset.search);
  return plain(search.value).split(/\s+/).every((word) => text.includes(word));
}

// Show one page of the rows that match the search: the page with `row` on it, if given.
function showPage(row) {
  const rows = [...document.querySelectorAll("tr[data-search]")];
  const found = rows.filter(matches);
  const size = Number(perPage.value);
  if (row) pageNumber = Math.floor(found.indexOf(row) / size);
  // The last page may have gone, if its rows were deleted
  pageNumber = Math.max(Math.min(pageNumber, Math.ceil(found.length / size) - 1), 0);
  const start = pageNumber * size;
  const shown = found.slice(start, start + size);

  for (const each of rows) each.hidden = true;
  for (const each of shown) each.hidden = false;
  document.querySelector("#no-match").hidden = !rows.length || found.length > 0;
  document.querySelector("#pager").hidden = rows.length <= Number(perPage.options[0].value);
  document.querySelector("#page-range").textContent =
    `${Math.min(start + 1, found.length)}–${start + shown.length} of ${found.length}`;
  document.querySelector("#previous-page").disabled = pageNumber === 0;
  document.querySelector("#next-page").disabled = start + size >= found.length;
}

function turnPage(by) {
  pageNumber += by;
  showPage();
  scrollTo(0, 0);
}

if (search) {
  const restart = () => {
    pageNumber = 0;
    showPage();
  };
  search.addEventListener("input", restart);
  perPage.addEventListener("change", () => {
    localStorage.setItem("per-page", perPage.value);
    restart();
  });
  document.querySelector("#previous-page").addEventListener("click", () => turnPage(-1));
  document.querySelector("#next-page").addEventListener("click", () => turnPage(1));

  const remembered = [...perPage.options].find((option) => option.value === localStorage.getItem("per-page"));
  if (remembered) remembered.selected = true;
  showPage(); // the browser may also have restored earlier search text
}

// ---- downloading: YouTube -> our server -> ffmpeg.wasm -> a saved file --------

let ffmpeg;
let onConvertProgress; // set while a track converts

async function loadFFmpeg() {
  if (!ffmpeg) {
    const { FFmpeg } = await import("./ffmpeg/index.js");
    ffmpeg = new FFmpeg();
    ffmpeg.on("log", ({ message }) => console.debug(message));
    ffmpeg.on("progress", ({ progress }) => onConvertProgress?.(progress));
  }
  // False the first time, and again after a crash or terminate()
  if (!ffmpeg.loaded) {
    await ffmpeg.load({ coreURL: new URL("./ffmpeg/ffmpeg-core.js", import.meta.url).href });
  }
}

// One track at a time: there is a single ffmpeg, and it keeps files in memory.
let queue = Promise.resolve();

function enqueue(row) {
  row.querySelector("[data-download]").disabled = true;
  show(row, "Waiting…");
  queue = queue.then(() => run(row));
}

// `fraction` fills the progress bar; without it the bar just shows activity.
function show(row, text, fraction) {
  const job = row.querySelector(".job");
  const bar = job.querySelector("progress");
  job.hidden = false;
  job.classList.remove("error", "done");
  bar.hidden = false;
  if (fraction === undefined) bar.removeAttribute("value");
  else bar.value = Math.min(Math.max(fraction, 0), 1);
  job.querySelector("[role=status]").textContent = text;
}

function finish(row, text, failed = false) {
  show(row, text);
  row.querySelector(".job").classList.add(failed ? "error" : "done");
  row.querySelector("progress").hidden = true;
  row.querySelector("[data-download]").disabled = false;
}

// A row leaves the page when its track is edited or deleted; its job then stops.
async function run(row) {
  if (!row.isConnected) return;
  try {
    const source = await fetchSource(row);
    if (!source) return;
    show(row, "Loading converter…");
    await loadFFmpeg();
    if (!row.isConnected) return;
    const file = await convert(row, source);
    save(file, `${row.dataset.title}.${row.dataset.format}`);
    // The file is safely saved, so failing to note its size isn't worth an error
    await recordSize(row, file.length).catch(console.error);
    finish(row, "Downloaded");
  } catch (err) {
    if (!row.isConnected) return;
    console.error(err);
    finish(row, err.message, true);
  }
}

async function fetchSource(row) {
  show(row, "Contacting YouTube…");
  const response = await fetch(row.dataset.source);
  if (response.redirected) return location.reload(); // session expired: go and log in
  if (!response.ok) throw new Error((response.status === 502 && await response.text()) || `Download failed (${response.status})`);

  const total = Number(response.headers.get("Content-Length"));
  const reader = response.body.getReader();
  const chunks = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (!row.isConnected) return void reader.cancel();
    chunks.push(value);
    received += value.length;
    show(row, "Downloading…", total ? received / total : undefined);
  }
  return new Uint8Array(await new Blob(chunks).arrayBuffer());
}

async function convert(row, source) {
  const { title, artist, album, genre, format, encoder, bitrate } = row.dataset;
  // An empty value leaves that tag out of the file
  const tags = Object.entries({ title, artist, album, genre }).flatMap(([name, value]) => ["-metadata", `${name}=${value}`]);
  const output = `output.${format}`;
  onConvertProgress = (progress) => {
    if (row.isConnected) show(row, "Converting…", progress);
    else ffmpeg.terminate();
  };
  show(row, "Converting…", 0);
  try {
    await ffmpeg.writeFile("input", source);
    const status = await ffmpeg.exec([
      "-i", "input", "-vn", "-c:a", encoder, "-b:a", `${bitrate}k`, ...tags, output,
    ]);
    if (status !== 0) throw new Error(`Conversion failed (ffmpeg status ${status})`);
    return await ffmpeg.readFile(output);
  } finally {
    onConvertProgress = undefined;
    // Free the memory; either may be missing if something above failed.
    await ffmpeg.deleteFile("input").catch(() => {});
    await ffmpeg.deleteFile(output).catch(() => {});
  }
}

async function recordSize(row, size) {
  const response = await fetch(row.dataset.sizeUrl, {
    method: "PUT",
    headers: JSON.parse(document.body.getAttribute("hx-headers:inherited")), // the CSRF token
    body: new URLSearchParams({ size }),
  });
  if (!response.ok || response.redirected) throw new Error("Couldn't record the file's size");
  const text = await response.text();
  for (const cell of row.querySelectorAll(".size")) cell.textContent = text;
}

function save(data, filename) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([data]));
  link.download = filename; // the browser replaces characters files can't have
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
