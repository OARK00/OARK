// Bulk import's file handling. The download holds the only copy of every
// secret, so what goes in and comes out must be exact.
import assert from "node:assert/strict";
import test from "node:test";
import { IMPORT_MAX, findProblems, parseNames, secretsCsv, toBatches } from "../src/components/deviceImport.js";

test("names come from the first column, without a heading or blank lines", () => {
  const text = "﻿Device name,serial\r\nLight 1,A1\r\n\r\n  Light   2 ,A2\nLight 3\n";
  assert.deepEqual(parseNames(text), ["Light 1", "Light 2", "Light 3"]);
});

test("a quoted name may hold commas and quotes", () => {
  assert.deepEqual(parseNames('name\n"Hall, ""north"" 1",x\n'), ['Hall, "north" 1']);
});

test("a name that only looks like a heading later in the file is kept", () => {
  assert.deepEqual(parseNames("Light 1\nname\n"), ["Light 1", "name"]);
});

test("duplicates, taken names, long names and size are all reported", () => {
  const taken = new Set(["light 9"]);
  const problems = findProblems(["Light 1", "LIGHT  1", "Light 9", "x".repeat(101)], taken);
  assert.equal(problems.length, 3);
  assert.match(problems[0], /twice/);
  assert.match(problems[1], /"Light 9" already exists/);
  assert.match(problems[2], /longer than 100/);
  assert.equal(findProblems([], new Set()).length, 1);
  assert.match(findProblems(Array.from({ length: IMPORT_MAX + 1 }, (_, i) => `L ${i}`), new Set())[0], /limit/);
});

test("batches cover every name once, in order", () => {
  const names = Array.from({ length: 61 }, (_, i) => `L ${i}`);
  const batches = toBatches(names, 25);
  assert.deepEqual(batches.map((b) => b.length), [25, 25, 11]);
  assert.deepEqual(batches.flat(), names);
});

test("the secrets file is exact, and a spreadsheet can't run a name as a formula", () => {
  const csv = secretsCsv([
    { name: "Light 1", id: "id-1", secret: "s1" },
    { name: 'Hall, "north"', id: "id-2", secret: "s2" },
    { name: "=HYPERLINK(1)", id: "id-3", secret: "s3" },
  ]);
  assert.equal(
    csv,
    'name,device_id,secret\r\nLight 1,id-1,s1\r\n"Hall, ""north""",id-2,s2\r\n\'=HYPERLINK(1),id-3,s3\r\n'
  );
});
