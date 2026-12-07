#!/usr/bin/env node
/**
 * Zero-dependency offline PowerPoint (.pptx) extractor for Umeko Desktop.
 * Uses only Node.js built-ins (fs, path, zlib) to parse OOXML ZIP archives:
 * extracts slide order, titles, text/tables, speaker notes, and embedded media.
 *
 * Usage:
 *   node extract-pptx-offline.mjs <input.pptx> [output_dir]
 */
import { mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { basename, extname, join, posix, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { inflateRawSync } from "node:zlib";

const EOCD_SIG = 0x06054b50;
const CD_SIG = 0x02014b50;
const LFH_SIG = 0x04034b50;
const FILE_LIMIT = 48 * 1024 * 1024;
const MEMBER_LIMIT = 16 * 1024 * 1024;
const MAX_ENTRIES = 4096;
const MAX_SLIDES = 100;
const IMAGES = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"]);

function readZipEntries(buffer) {
  let eocdOffset = -1;
  const minOffset = Math.max(0, buffer.length - 65557);
  for (let i = buffer.length - 22; i >= minOffset; i--) {
    if (buffer.readUInt32LE(i) === EOCD_SIG) {
      eocdOffset = i;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error("Invalid PPTX archive: ZIP end-of-central-directory signature not found");
  }

  const totalEntries = buffer.readUInt16LE(eocdOffset + 10);
  const cdOffset = buffer.readUInt32LE(eocdOffset + 16);
  if (!totalEntries || totalEntries > MAX_ENTRIES || cdOffset >= eocdOffset)
    throw new Error("Unsupported PowerPoint ZIP directory");
  const entries = new Map();
  let remaining = 64 * 1024 * 1024;

  let ptr = cdOffset;
  for (let i = 0; i < totalEntries; i++) {
    if (ptr + 46 > buffer.length || buffer.readUInt32LE(ptr) !== CD_SIG) {
      throw new Error("Invalid PPTX archive: corrupt central directory header");
    }
    const method = buffer.readUInt16LE(ptr + 10);
    const compressedSize = buffer.readUInt32LE(ptr + 20);
    const size = buffer.readUInt32LE(ptr + 24);
    const nameLen = buffer.readUInt16LE(ptr + 28);
    const extraLen = buffer.readUInt16LE(ptr + 30);
    const commentLen = buffer.readUInt16LE(ptr + 32);
    const localHeaderOffset = buffer.readUInt32LE(ptr + 42);
    const name = buffer.subarray(ptr + 46, ptr + 46 + nameLen).toString("utf8");
    ptr += 46 + nameLen + extraLen + commentLen;

    if (ptr > eocdOffset || entries.has(name)) throw new Error("Invalid PowerPoint ZIP directory");
    entries.set(name, { method, compressedSize, size, localHeaderOffset });
  }

  return {
    names: [...entries.keys()],
    has(name) {
      return entries.has(name);
    },
    readBuffer(name) {
      const entry = entries.get(name);
      if (!entry) return null;
      const off = entry.localHeaderOffset;
      if (off + 30 > buffer.length || buffer.readUInt32LE(off) !== LFH_SIG) {
        throw new Error(`Corrupt local header for ZIP entry: ${name}`);
      }
      const lfhNameLen = buffer.readUInt16LE(off + 26);
      const lfhExtraLen = buffer.readUInt16LE(off + 28);
      const dataStart = off + 30 + lfhNameLen + lfhExtraLen;
      if (dataStart + entry.compressedSize > cdOffset || entry.size > Math.min(MEMBER_LIMIT, remaining))
        throw new Error("PowerPoint extraction exceeded its size limit");
      const slice = buffer.subarray(dataStart, dataStart + entry.compressedSize);
      if (![0, 8].includes(entry.method)) throw new Error("Unsupported PowerPoint ZIP compression");
      const data = entry.method === 0 ? Buffer.from(slice)
        : inflateRawSync(slice, {maxOutputLength: Math.max(1, entry.size)});
      if (data.length !== entry.size) throw new Error("PowerPoint ZIP entry size does not match its directory");
      remaining -= data.length;
      return data;
    },
    readText(name) {
      const buf = this.readBuffer(name);
      return buf ? buf.toString("utf8") : "";
    },
  };
}

function decodeXmlEntities(str) {
  return str
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(parseInt(dec, 10)))
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, "&");
}

function parseAttributes(tag) {
  const attrs = {};
  const re = /([A-Za-z0-9_:-]+)\s*=\s*"([^"]*)"/g;
  let m;
  while ((m = re.exec(tag)) !== null) {
    attrs[m[1]] = decodeXmlEntities(m[2]);
  }
  return attrs;
}

function parseRelationships(xml) {
  const rels = new Map();
  if (!xml) return rels;
  const re = /<Relationship\b[^>]*>/g;
  let m;
  while ((m = re.exec(xml)) !== null) {
    const attrs = parseAttributes(m[0]);
    if (attrs.Id && attrs.Target) {
      rels.set(attrs.Id, { type: attrs.Type || "", target: attrs.Target, mode: attrs.TargetMode || "" });
    }
  }
  return rels;
}

function resolveZipTarget(baseEntryPath, target) {
  if (/^[a-z]+:\/\//i.test(target)) return target;
  if (target.startsWith("/")) return target.slice(1);
  return posix.normalize(posix.join(posix.dirname(baseEntryPath), target));
}

function extractParagraphsFromXml(xmlFragment) {
  const paragraphs = [];
  const pRe = /<a:p\b[^>]*>([\s\S]*?)<\/a:p>/g;
  let pm;
  while ((pm = pRe.exec(xmlFragment)) !== null) {
    const runs = [];
    const tRe = /<a:t\b[^>]*>([\s\S]*?)<\/a:t>/g;
    let tm;
    while ((tm = tRe.exec(pm[1])) !== null) {
      runs.push(decodeXmlEntities(tm[1]));
    }
    const line = runs.join("").trim();
    if (line) paragraphs.push(line);
  }
  return paragraphs;
}

function extractSlideText(slideXml) {
  let title = "";
  const content = [];

  const spRe = /<p:sp\b[^>]*>([\s\S]*?)<\/p:sp>/g;
  let sm;
  while ((sm = spRe.exec(slideXml)) !== null) {
    const block = sm[1];
    const paragraphs = extractParagraphsFromXml(block);
    if (!paragraphs.length) continue;
    const text = paragraphs.join("\n");
    const isTitle = /<p:ph\b[^>]*type="(?:title|ctrTitle)"/i.test(block);
    if (isTitle && !title) {
      title = text;
    } else {
      content.push({ type: "text", content: text });
    }
  }

  const tblRe = /<a:tbl\b[^>]*>([\s\S]*?)<\/a:tbl>/g;
  let tm;
  while ((tm = tblRe.exec(slideXml)) !== null) {
    const rows = [];
    const trRe = /<a:tr\b[^>]*>([\s\S]*?)<\/a:tr>/g;
    let trm;
    while ((trm = trRe.exec(tm[1])) !== null) {
      const cells = [];
      const tcRe = /<a:tc\b[^>]*>([\s\S]*?)<\/a:tc>/g;
      let tcm;
      while ((tcm = tcRe.exec(trm[1])) !== null) {
        cells.push(extractParagraphsFromXml(tcm[1]).join(" "));
      }
      if (cells.length) rows.push(cells);
    }
    if (rows.length) {
      content.push({ type: "table", rows });
    }
  }

  if (!title && content.length > 0 && content[0].type === "text") {
    const firstLine = content[0].content.split("\n")[0];
    if (firstLine.length <= 120) {
      title = firstLine;
    }
  }

  return { title, content };
}

function getOrderedSlideEntries(zip) {
  const presXml = zip.readText("ppt/presentation.xml");
  const presRels = parseRelationships(zip.readText("ppt/_rels/presentation.xml.rels"));
  const ordered = [];
  if (presXml && presRels.size > 0) {
    const re = /<p:sldId\b[^>]*>/g;
    let m;
    while ((m = re.exec(presXml)) !== null) {
      const attrs = parseAttributes(m[0]);
      const rId = attrs["r:id"];
      const rel = rId && presRels.get(rId);
      if (rel) {
        const entryPath = resolveZipTarget("ppt/presentation.xml", rel.target);
        if (zip.has(entryPath)) ordered.push(entryPath);
      }
    }
  }
  if (ordered.length > 0) return ordered;

  return zip.names
    .filter((n) => /^ppt\/slides\/slide\d+\.xml$/i.test(n))
    .sort((a, b) => {
      const na = parseInt(a.match(/(\d+)/)?.[1] || "0", 10);
      const nb = parseInt(b.match(/(\d+)/)?.[1] || "0", 10);
      return na - nb;
    });
}

export function extractPptx(pptxPath, outputDir = ".") {
  const absPptx = resolve(pptxPath);
  const input = statSync(absPptx);
  if (extname(absPptx).toLowerCase() !== ".pptx" || !input.isFile() || input.size > FILE_LIMIT)
    throw new Error("Choose a PowerPoint file up to 48 MiB");
  const zip = readZipEntries(readFileSync(absPptx));
  const slideEntries = getOrderedSlideEntries(zip);
  if (!slideEntries.length || slideEntries.length > MAX_SLIDES)
    throw new Error("Choose a PowerPoint file with 1 to 100 slides");
  const absOut = resolve(outputDir);
  const assetsDir = join(absOut, "assets");
  mkdirSync(assetsDir, { recursive: true });

  const slides = [];

  slideEntries.forEach((slideEntry, idx) => {
    const slideNumber = idx + 1;
    const slideXml = zip.readText(slideEntry);
    const { title, content } = extractSlideText(slideXml);

    const slideFile = posix.basename(slideEntry);
    const relsEntry = posix.join(posix.dirname(slideEntry), "_rels", `${slideFile}.rels`);
    const rels = parseRelationships(zip.readText(relsEntry));

    const images = [];
    let notes = "";

    for (const rel of rels.values()) {
      if (rel.mode.toLowerCase() === "external") continue;
      const targetEntry = resolveZipTarget(slideEntry, rel.target);

      if (/\/relationships\/image$/i.test(rel.type) && zip.has(targetEntry)) {
        const ext = (extname(targetEntry).slice(1) || "bin").toLowerCase();
        if (!IMAGES.has(ext)) continue;
        const blob = zip.readBuffer(targetEntry);
        const imgName = `slide${slideNumber}_img${images.length + 1}.${ext}`;
        writeFileSync(join(assetsDir, imgName), blob);
        images.push({
          path: `assets/${imgName}`,
          sourceEntry: targetEntry,
          bytes: blob.length,
        });
      } else if (/\/relationships\/notesSlide$/i.test(rel.type) && zip.has(targetEntry)) {
        const notesXml = zip.readText(targetEntry);
        notes = extractParagraphsFromXml(notesXml).join("\n");
      }
    }

    slides.push({
      number: slideNumber,
      title,
      content,
      images,
      notes,
    });
  });

  const jsonPath = join(absOut, "extracted-slides.json");
  const serialized = JSON.stringify(slides, null, 2);
  if (Buffer.byteLength(serialized) > 8 * 1024 * 1024) throw new Error("PowerPoint slide text exceeded its extraction limit");
  writeFileSync(jsonPath, serialized, "utf8");

  return {
    sourceFile: absPptx,
    outputDir: absOut,
    extractedJson: jsonPath,
    slideCount: slides.length,
    totalImages: slides.reduce((sum, s) => sum + s.images.length, 0),
    slides,
  };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [, , input, outDir] = process.argv;
  if (!input) {
    console.error("Usage: node extract-pptx-offline.mjs <input.pptx> [output_dir]");
    process.exit(1);
  }
  const result = extractPptx(input, outDir || ".");
  console.log(`Extracted ${result.slideCount} slides (${result.totalImages} images) to ${result.extractedJson}`);
  for (const s of result.slides) {
    console.log(`  Slide ${s.number}: ${s.title || "(no title)"} — ${s.images.length} image(s)`);
  }
}
