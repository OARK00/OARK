// Bulk import: a CSV of device names in, a CSV of IDs and secrets out.
// The server checks everything again (backend/app/modules/devices/router.py);
// checking here first lets the person fix the file before anything is made.
import { nameKey } from "./names.js";

// One file at most. Each request carries IMPORT_BATCH, which must stay at or
// under the server's IMPORT_BATCH_MAX (50).
export const IMPORT_MAX = 500;
export const IMPORT_BATCH = 25;
export const NAME_MAX = 100;
// Longer than the app's usual 20 s: a batch the server finished but the
// browser stopped waiting for has secrets nobody will ever see.
export const IMPORT_TIMEOUT_MS = 120000;

// The first value of one CSV line, with "quoted, values" understood.
function firstField(line) {
  if (!line.startsWith('"')) return line.split(",")[0];
  let value = "";
  for (let i = 1; i < line.length; i++) {
    if (line[i] === '"' && line[i + 1] === '"') {
      value += '"';
      i++;
    } else if (line[i] === '"') {
      break;
    } else {
      value += line[i];
    }
  }
  return value;
}

// Names from the file: the first column of each line, blank lines skipped,
// and a heading such as "name" or "Device name" dropped.
export function parseNames(text) {
  const names = text
    .replace(/^﻿/, "")
    .split(/\r?\n/)
    .map((line) => firstField(line.trim()).trim().split(/\s+/).join(" "))
    .filter(Boolean);
  if (names.length && /^(device\s*)?names?$/i.test(names[0])) names.shift();
  return names;
}

// Everything wrong with the list, as sentences to show.
export function findProblems(names, taken) {
  const problems = [];
  const seen = new Set();
  if (names.length === 0) problems.push("The file has no device names.");
  if (names.length > IMPORT_MAX) problems.push(`The file has ${names.length} names; the limit is ${IMPORT_MAX}.`);
  for (const name of names) {
    const key = nameKey(name);
    if (name.length > NAME_MAX) problems.push(`"${name.slice(0, 30)}…" is longer than ${NAME_MAX} characters.`);
    else if (seen.has(key)) problems.push(`"${name}" is in the file twice.`);
    else if (taken.has(key)) problems.push(`A device named "${name}" already exists.`);
    seen.add(key);
  }
  return problems;
}

export function toBatches(names, size = IMPORT_BATCH) {
  const batches = [];
  for (let i = 0; i < names.length; i += size) batches.push(names.slice(i, i + size));
  return batches;
}

// One CSV cell. Quoted when needed, and a leading = + - @ is made harmless,
// because a spreadsheet would otherwise run it as a formula.
function cell(value) {
  let text = String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function secretsCsv(devices) {
  const lines = ["name,device_id,secret", ...devices.map((d) => [d.name, d.id, d.secret].map(cell).join(","))];
  return lines.join("\r\n") + "\r\n";
}
