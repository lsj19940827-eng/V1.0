import fs from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { createHash } from 'node:crypto';

// Called after the spreadsheet skill's one-time operation marker. The source
// JSON contains lightweight tabular results, never geometry or terrain payloads.
const [inputArgument, outputArgument] = process.argv.slice(2);
if (!inputArgument || !outputArgument) {
  throw new Error('Usage: node build_shuangqiao_workbook.mjs workbookdata.json output.xlsx');
}
const inputPath = path.resolve(inputArgument);
const outputPath = path.resolve(outputArgument);
const dataBytes = await fs.readFile(inputPath);
const data = JSON.parse(dataBytes.toString('utf8').replace(/^\uFEFF/, ''));
const evidenceDirectory = path.resolve(data.evidenceDirectory ?? path.join(path.dirname(outputPath), '验收证据', '工程量表'));
const runtimeModules = 'C:/Users/Lenovo/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules';

function columnName(index) {
  let n = index, text = '';
  while (n > 0) { n--; text = String.fromCharCode(65 + (n % 26)) + text; n = Math.floor(n / 26); }
  return text;
}
function qualified(sheetName, cell) { return `'${sheetName.replaceAll("'", "''")}'!${cell}`; }
function digest(bytes) { return createHash('sha256').update(bytes).digest('hex'); }
function fail(message) { throw new Error(message); }
function jsonScalar(value, context) {
  if (value === undefined || value === null) return null;
  if (typeof value === 'number' && !Number.isFinite(value)) fail(`Non-finite number at ${context}`);
  if (!['number', 'string', 'boolean'].includes(typeof value)) fail(`Unsupported cell value at ${context}`);
  return value;
}
function formulaCell(value) {
  return typeof value === 'string' && value.startsWith('=') ? value :
    value && typeof value === 'object' && typeof value.formula === 'string' ? value.formula : null;
}
function displayWidth(value) {
  return String(value ?? '').split('\n').reduce((max, line) => Math.max(max, [...line].reduce((n, c) => n + (/[^\u0000-\u00ff]/.test(c) ? 2 : 1), 0)), 0);
}
if (!Array.isArray(data.sheets) || data.sheets.length === 0) fail('No worksheets provided');
const seen = new Set();
const specifications = data.sheets.map((spec, index) => {
  if (!spec.name || spec.name.length > 31 || /[\\/?*\[\]:]/.test(spec.name) || seen.has(spec.name)) fail(`Invalid/duplicate sheet name: ${spec.name}`);
  seen.add(spec.name);
  if (!Array.isArray(spec.rows) || !spec.rows.length || spec.rows.some(row => !Array.isArray(row))) fail(`No rectangular source rows: ${spec.name}`);
  const columns = Math.max(...spec.rows.map(row => row.length));
  if (!columns) fail(`No source columns: ${spec.name}`);
  if (spec.expectedRows !== undefined && spec.rows.length !== spec.expectedRows) fail(`Source row count differs for ${spec.name}`);
  const formulas = [];
  const rows = spec.rows.map((row, r) => Array.from({ length: columns }, (_, c) => {
    const value = row[c], formula = formulaCell(value);
    if (formula) { formulas.push({ cell: `${columnName(c + 1)}${r + 1}`, formula }); return null; }
    return jsonScalar(value, `${spec.name}!${columnName(c + 1)}${r + 1}`);
  }));
  for (const entry of spec.formulas ?? []) {
    if (!entry.cell || !/^\$?[A-Z]+\$?\d+$/i.test(entry.cell) || typeof entry.formula !== 'string' || !entry.formula.startsWith('=')) fail(`Invalid formula in ${spec.name}`);
    formulas.push(entry);
  }
  return { ...spec, rows, columns, formulas, index };
});
if (data.expected?.sheetCount !== undefined && data.expected.sheetCount !== specifications.length) fail('Unexpected source worksheet count');
await fs.mkdir(evidenceDirectory, { recursive: true });
const modulesJunction = path.join(evidenceDirectory, 'node_modules');
try { await fs.symlink(runtimeModules, modulesJunction, 'junction'); }
catch (error) { if (error.code !== 'EEXIST') throw error; }
const resolution = createRequire(path.join(evidenceDirectory, 'bundle-resolution.cjs'));
const { Workbook, SpreadsheetFile, FileBlob } = await import(pathToFileURL(resolution.resolve('@oai/artifact-tool')).href);

const workbook = Workbook.create();
const sheets = new Map(specifications.map(spec => [spec.name, workbook.worksheets.add(spec.name)]));
const font = 'Microsoft YaHei';
const navy = '#17365D', ink = '#243446', paleBlue = '#EDF3F8';
const manifest = [];
for (const spec of specifications) {
  const sheet = sheets.get(spec.name);
  const endColumn = columnName(spec.columns), endRow = spec.rows.length;
  const extent = sheet.getRange(`A1:${endColumn}${endRow}`);
  sheet.showGridLines = false;
  extent.values = spec.rows;
  extent.format.font = { name: font, size: 10, color: ink };
  extent.format.verticalAlignment = 'center';
  extent.format.rowHeight = Math.min(409, spec.rowHeight ?? 25);
  extent.setNumberFormat('#,##0.000');
  if (spec.tabColor || spec.index === 0) sheet.tabColor = spec.tabColor ?? navy;
  const actualWidths = [];
  for (let c = 0; c < spec.columns; c++) {
    const col = columnName(c + 1), colRange = sheet.getRange(`${col}1:${col}${endRow}`);
    const longest = Math.max(...spec.rows.slice(0, 200).map(row => displayWidth(row[c])));
    const width = spec.widths?.[c] ?? Math.min(50, Math.max(13, longest + 2));
    actualWidths[c] = width;
    colRange.format.columnWidth = width;
    if ((spec.wrapColumns ?? []).includes(c + 1)) colRange.format.wrapText = true;
  }
  // Approximate Excel's wrapped line count from character display width. Keep
  // human-supplied row heights authoritative, including unusually long station
  // applicability lists in the missing-parameter schedule.
  const explicitHeights = spec.rowHeights ?? {};
  const headerRows = new Set(spec.headerRows ?? [1]);
  for (let r = 0; r < spec.rows.length; r++) {
    const rowNumber = r + 1;
    if (Object.hasOwn(explicitHeights, String(rowNumber))) continue;
    const wrappedColumns = headerRows.has(rowNumber)
      ? Array.from({ length: spec.columns }, (_, c) => c + 1)
      : spec.wrapColumns ?? [];
    let lines = 1;
    for (const oneBasedColumn of wrappedColumns) {
      const c = oneBasedColumn - 1;
      const available = Math.max(1, (actualWidths[c] ?? 13) - 2);
      const value = spec.rows[r][c];
      if (value === null || value === undefined) continue;
      const cellLines = String(value).split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(displayWidth(line) / available)), 0);
      lines = Math.max(lines, cellLines);
    }
    const baseHeight = headerRows.has(rowNumber) ? (spec.headerHeight ?? 42) : (spec.rowHeight ?? 25);
    const height = Math.min(409, Math.max(baseHeight, lines * 14.5 + 9));
    sheet.getRange(`A${rowNumber}:${endColumn}${rowNumber}`).format.rowHeight = height;
  }
  for (const rowNumber of spec.headerRows ?? [1]) {
    if (rowNumber < 1 || rowNumber > endRow) fail(`Header row outside ${spec.name}`);
    const headerEndColumn = spec.headerEndColumns?.[String(rowNumber)] ?? endColumn;
    sheet.getRange(`A${rowNumber}:${headerEndColumn}${rowNumber}`).format = {
      fill: navy, font: { name: font, size: 10, bold: true, color: '#FFFFFF' },
      horizontalAlignment: 'center', verticalAlignment: 'center', wrapText: true,
      borders: { insideVertical: { style: 'thin', color: '#FFFFFF' } },
    };
  }
  for (const rowNumber of spec.titleRows ?? []) {
    sheet.getRange(`A${rowNumber}:${endColumn}${rowNumber}`).format = {
      font: { name: font, size: 14, bold: true, color: navy }, rowHeight: 32,
    };
  }
  for (const rowNumber of spec.totalRows ?? []) {
    sheet.getRange(`A${rowNumber}:${endColumn}${rowNumber}`).format = {
      fill: paleBlue, font: { name: font, size: 10, bold: true, color: navy },
      borders: { top: { style: 'thin', color: '#8CA5BF' } }, rowHeight: 28,
    };
  }
  for (const rowNumber of spec.noteRows ?? []) {
    sheet.getRange(`A${rowNumber}:${endColumn}${rowNumber}`).format = {
      fill: '#FFF2CC', font: { name: font, size: 10, color: '#715200' },
      wrapText: true, rowHeight: 48,
    };
  }
  for (const range of spec.inputRanges ?? []) sheet.getRange(range).format.fill = '#FFF2CC';
  for (const [range, numberFormat] of Object.entries(spec.numberFormats ?? {})) sheet.getRange(range).setNumberFormat(numberFormat);
  for (const [rowNumber, height] of Object.entries(spec.rowHeights ?? {})) sheet.getRange(`A${rowNumber}:${endColumn}${rowNumber}`).format.rowHeight = Math.min(409, height);
  for (const [range, alignment] of Object.entries(spec.alignments ?? {})) sheet.getRange(range).format.horizontalAlignment = alignment;
  for (const entry of spec.formulas) sheet.getRange(entry.cell).formulas = [[entry.formula]];
  if (spec.freezeRows !== 0) sheet.freezePanes.freezeRows(spec.freezeRows ?? 1);
  if (spec.freezeColumns) sheet.freezePanes.freezeColumns(spec.freezeColumns);
  manifest.push({ name: spec.name, rows: endRow, columns: spec.columns,
    numericInputs: spec.rows.flat().filter(x => typeof x === 'number').length,
    textInputs: spec.rows.flat().filter(x => typeof x === 'string').length,
    formulas: spec.formulas.length });
}

function valueAt(sheet, cell) {
  if (!sheets.has(sheet)) fail(`Unknown worksheet ${sheet}`);
  return sheets.get(sheet).getRange(cell).values[0][0];
}
function requireNumber(actual, expected, tolerance, label) {
  if (typeof actual !== 'number' || Math.abs(actual - expected) > tolerance) fail(`${label}: expected ${expected}, received ${actual}`);
}
workbook.recalculate();
const checkResults = [];
for (const check of data.expected?.checks ?? []) {
  const actual = valueAt(check.sheet, check.cell), tolerance = check.tolerance ?? 0.0005;
  if (typeof check.value === 'number') requireNumber(actual, check.value, tolerance, qualified(check.sheet, check.cell));
  else if (actual !== check.value) fail(`Value differs at ${qualified(check.sheet, check.cell)}`);
  checkResults.push({ ...check, actual, passed: true });
}

// Exercise a source change and restore it before the final verification/export.
// A direct cross-sheet SUM supplies a deterministic default probe.
let probes = data.recalculationProbes ?? [];
if (!probes.length) {
  for (const spec of specifications) {
    for (const formula of spec.formulas) {
      const match = /^=SUM\((?:'((?:[^']|'')+)'|([^'!]+))!\$?([A-Z]+)\$?(\d+):\$?\3\$?\d+\)$/i.exec(formula.formula);
      if (!match) continue;
      const sourceSheet = (match[1] ?? match[2]).replaceAll("''", "'"), sourceCell = `${match[3]}${match[4]}`;
      if (typeof valueAt(sourceSheet, sourceCell) !== 'number') continue;
      probes = [{ source: { sheet: sourceSheet, cell: sourceCell }, delta: 1,
        targets: [{ sheet: spec.name, cell: formula.cell, multiplier: 1 }] }];
      break;
    }
    if (probes.length) break;
  }
}
const probeResults = [];
for (const probe of probes) {
  const sourceRange = sheets.get(probe.source.sheet)?.getRange(probe.source.cell);
  if (!sourceRange) fail('Invalid recalculation source');
  const originalValue = sourceRange.values[0][0], originalFormula = sourceRange.formulas[0]?.[0];
  if (typeof originalValue !== 'number' || originalFormula) fail('Recalculation source must be a numeric input');
  const delta = probe.delta ?? 1;
  const before = probe.targets.map(target => valueAt(target.sheet, target.cell));
  try {
    sourceRange.values = [[originalValue + delta]];
    workbook.recalculate();
    probe.targets.forEach((target, i) => requireNumber(valueAt(target.sheet, target.cell), before[i] + delta * (target.multiplier ?? 1), target.tolerance ?? 1e-6, `Recalculation ${qualified(target.sheet, target.cell)}`));
  } finally {
    sourceRange.values = [[originalValue]];
    workbook.recalculate();
  }
  probe.targets.forEach((target, i) => requireNumber(valueAt(target.sheet, target.cell), before[i], target.tolerance ?? 1e-6, `Restored ${qualified(target.sheet, target.cell)}`));
  probeResults.push({ ...probe, passed: true, originalInputRestored: true });
}

const errorPattern = /#REF!|#DIV\/0!|#VALUE!|#NAME\?|#N\/A|#NUM!|#NULL!|#SPILL!|#CALC!/;
const errors = [], inspections = [];
for (const spec of specifications) {
  const matrix = sheets.get(spec.name).getRange(`A1:${columnName(spec.columns)}${spec.rows.length}`).values;
  matrix.forEach((row, r) => row.forEach((value, c) => {
    if (typeof value === 'string' && errorPattern.test(value)) errors.push({ sheet: spec.name, cell: `${columnName(c + 1)}${r + 1}`, value });
  }));
  const inspection = await workbook.inspect({ kind: 'table', range: qualified(spec.name, `A1:${columnName(Math.min(spec.columns, 12))}${Math.min(spec.rows.length, 20)}`),
    include: 'values,formulas', tableMaxRows: 20, tableMaxCols: 12, maxChars: 12000 });
  inspections.push({ sheet: spec.name, result: inspection.ndjson ?? inspection });
}
if (errors.length) fail(`Formula errors: ${JSON.stringify(errors.slice(0, 20))}`);
const errorScan = await workbook.inspect({ kind: 'match', searchTerm: '#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!',
  options: { useRegex: true, maxResults: 100 }, summary: 'final formula error scan', maxChars: 5000 });
const previews = [...(data.reusedPreviews ?? [])];
for (const spec of specifications) {
  const ranges = spec.renderRanges ?? [spec.renderRange ?? `A1:${columnName(Math.min(spec.columns, 12))}${Math.min(spec.rows.length, 18)}`];
  if (spec.columns > 12 && !spec.renderRanges) ranges.push(`M1:${columnName(spec.columns)}${Math.min(spec.rows.length, 12)}`);
  for (let i = 0; i < ranges.length; i++) {
    const filename = `${String(spec.index + 1).padStart(2, '0')}_${spec.name.replaceAll(/[\\/:*?"<>|]/g, '_')}${i ? `_${i + 1}` : ''}.png`;
    const previewPath = path.join(evidenceDirectory, filename);
    const preview = await workbook.render({ sheetName: spec.name, range: ranges[i], scale: 1.4, format: 'png' });
    await fs.writeFile(previewPath, new Uint8Array(await preview.arrayBuffer()));
    previews.push({ sheet: spec.name, range: ranges[i], path: previewPath });
  }
}
await fs.mkdir(path.dirname(outputPath), { recursive: true });
const xlsx = await SpreadsheetFile.exportXlsx(workbook);
await xlsx.save(outputPath);
const exportedBytes = await fs.readFile(outputPath);
const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(outputPath));
const savedChecks = [];
for (const check of data.expected?.checks ?? []) {
  const actual = reopened.worksheets.getItem(check.sheet).getRange(check.cell).values[0][0];
  if (typeof check.value === 'number') requireNumber(actual, check.value, check.tolerance ?? 0.0005, `Saved ${qualified(check.sheet, check.cell)}`);
  else if (actual !== check.value) fail(`Saved value differs at ${qualified(check.sheet, check.cell)}`);
  savedChecks.push({ ...check, actual, passed: true });
}
const savedFormulaCounts = [];
let savedRawCells = 0;
for (const spec of specifications) {
  const savedSheet = reopened.worksheets.getItem(spec.name);
  const savedRange = savedSheet.getRange(`A1:${columnName(spec.columns)}${spec.rows.length}`);
  const saved = savedRange.formulas;
  const savedValues = savedRange.values;
  let count = 0;
  for (const row of saved) for (const formula of row) if (formula) count++;
  if (count !== spec.formulas.length) fail(`Formula count changed after export: ${spec.name}`);
  for (const formula of spec.formulas) {
    const actual = savedSheet.getRange(formula.cell).formulas[0][0];
    if (actual !== formula.formula) fail(`Formula changed after export: ${qualified(spec.name, formula.cell)}`);
  }
  const formulaAddresses = new Set(spec.formulas.map(entry => entry.cell));
  spec.rows.forEach((row, r) => row.forEach((expected, c) => {
    const cell = `${columnName(c + 1)}${r + 1}`;
    if (formulaAddresses.has(cell)) return;
    const actual = savedValues[r]?.[c] ?? null;
    if (typeof expected === 'number') requireNumber(actual, expected, 1e-9, `Saved raw ${qualified(spec.name, cell)}`);
    else if (actual !== expected) fail(`Raw cell changed after export: ${qualified(spec.name, cell)}`);
    savedRawCells++;
  }));
  savedFormulaCounts.push({ sheet: spec.name, count, passed: true });
}
const metadata = {
  passed: true, createdAt: new Date().toISOString(), authoringEngine: '@oai/artifact-tool',
  inputPath, inputSha256: digest(dataBytes), outputPath, outputSha256: digest(exportedBytes), outputBytes: exportedBytes.length,
  provenance: data.provenance ?? {},
  sheets: manifest, sheetCount: manifest.length, totalSourceRows: manifest.reduce((n, item) => n + item.rows, 0),
  totalNumericInputs: manifest.reduce((n, item) => n + item.numericInputs, 0),
  totalFormulaCells: manifest.reduce((n, item) => n + item.formulas, 0),
  expected: data.expected ?? {}, checks: checkResults, savedChecks, savedFormulaCounts, savedRawCells, recalculationProbes: probeResults,
  formulaErrors: errors, formulaErrorScan: errorScan.ndjson ?? errorScan, previews,
};
const metadataPath = path.join(evidenceDirectory, 'workbook_verification.json');
await fs.writeFile(metadataPath, JSON.stringify(metadata, null, 2));
await fs.writeFile(path.join(evidenceDirectory, 'workbook_inspections.json'), JSON.stringify(inspections, null, 2));
console.log(JSON.stringify({ passed: true, output: outputPath, metadata: metadataPath, sheets: manifest.length,
  sourceRows: metadata.totalSourceRows, formulaCells: metadata.totalFormulaCells, previews: previews.map(item => item.path) }));
