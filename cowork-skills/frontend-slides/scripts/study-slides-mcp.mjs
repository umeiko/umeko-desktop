// Offline Frontend Slides tools, adapted for Umeko's Study Buddy workspaces.
import { existsSync, mkdtempSync, readFileSync, realpathSync, readdirSync, rmSync, statSync } from "node:fs";
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { createInterface } from "node:readline";
import { extractPptx } from "./extract-pptx-offline.mjs";

const workspace = realpathSync(process.argv[2]);
const pageLimit = 96 * 1024;
const documentLimit = 4 * 1024 * 1024;
const projectPath = {type:"string", maxLength:2048, description:"Presentation source directory from the Study Buddy generation requirements."};
const operations = {
  validate_slide_html: {
    description:"Check a Study Buddy slide project for missing pages, remote dependencies and missing local media before publishing the offline HTML presentation.",
    inputSchema:{type:"object", properties:{projectPath, pages:{type:"integer", minimum:1, maximum:100}},
      required:["projectPath", "pages"], additionalProperties:false},
    run: validate,
  },
  extract_pptx_offline: {
    description:"Extract ordered slide text, tables, notes, and raster images from a selected PowerPoint reference into this presentation's working directory.",
    inputSchema:{type:"object", properties:{projectPath, pptxPath:{type:"string", maxLength:2048,
      description:"Path to a .pptx file in this Study Buddy topic's reference folder."}},
      required:["projectPath", "pptxPath"], additionalProperties:false},
    run: extract,
  },
};

function within(root, path) {
  const local = relative(root, path);
  return local !== ".." && !local.startsWith(".." + sep) && !isAbsolute(local);
}

function scopedPath(root, raw) {
  if (typeof raw !== "string" || !raw.trim() || raw.length > 2048) throw new Error("Provide a valid path");
  const path = resolve(root, raw);
  if (!within(root, path)) throw new Error("The path is outside this Study Buddy topic");
  const canonical = realpathSync(path);
  if (relative(path, canonical) || !within(root, canonical)) throw new Error("Redirected paths are unavailable");
  return canonical;
}

function project(raw) {
  const directory = scopedPath(workspace, raw);
  const request = dirname(directory);
  if (!statSync(directory).isDirectory() || basename(directory) !== "presentation" ||
      !/^[0-9a-f]{32}$/.test(basename(request)) || relative(join(workspace, ".requests"), dirname(request)))
    throw new Error("Use the presentation source directory from the generation requirements");
  return directory;
}

function readPart(root, name, limit = pageLimit) {
  const file = scopedPath(root, name);
  const info = statSync(file);
  if (!info.isFile() || !info.size || info.size > limit) throw new Error("Missing or invalid " + name);
  return readFileSync(file, "utf8").replace(/^\uFEFF/, "");
}

function verifyAssets(source, root, errors, name, fragment = true) {
  // Check active media and CSS dependencies. External citation links stay usable.
  const tags = source.matchAll(/<(?:img|script|link|source|video|audio|iframe|image|use)\b[^>]*>/gi);
  const matches = [
    ...Array.from(tags).flatMap(([tag]) => [...tag.matchAll(/\s(?:src|(?:xlink:)?href|poster)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))/gi)]),
    ...source.matchAll(/\burl\(\s*(?:"([^"]+)"|'([^']+)'|([^)\s]+))\s*\)/gi),
  ];
  if (/@import\b/i.test(source)) errors.add(name + " must use local CSS declarations");
  for (const [, double, single, plain] of matches) {
    const ref = (double || single || plain).trim();
    if (ref.startsWith("#")) continue;
    try {
      const asset = decodeURIComponent(ref.split(/[?#]/, 1)[0]);
      if (fragment && !asset.startsWith("assets/") || /^(?:[a-z][a-z\d+.-]*:|[\\/])/i.test(asset)) throw new Error();
      const base = fragment ? scopedPath(root, "assets") : root;
      if (!statSync(scopedPath(base, fragment ? asset.slice(7) : asset)).isFile()) throw new Error();
    } catch {
      errors.add(name + " has a missing or non-local asset: " + ref.slice(0, 160));
    }
  }
}

function validate(args) {
  const root = project(args.projectPath);
  if (!Number.isInteger(args.pages) || args.pages < 1 || args.pages > 100) throw new Error("Invalid page count");
  const errors = new Set();
  const check = (name, fn, limit) => {
    try { fn(readPart(root, name, limit)); }
    catch { errors.add("Missing or invalid " + name); }
  };
  if (existsSync(join(root, "index.html"))) {
    check("index.html", html => {
      if (!/^\s*(?:<!--[\s\S]*?-->\s*)*<(?:!doctype\s+html\b|html\b)/i.test(html)) throw new Error();
      verifyAssets(html, root, errors, "index.html", false);
    }, documentLimit);
    return {ok:errors.size === 0, pages:null, errors:[...errors].slice(0, 30)};
  }
  check("deck.json", text => {
    const info = JSON.parse(text);
    if (typeof info?.title !== "string" || !info.title.trim() || info.title.trim().length > 140) throw new Error();
  }, 4096);
  check("theme.css", css => verifyAssets(css, root, errors, "theme.css"));
  for (let page = 1; page <= args.pages; page += 1) {
    const name = "slides/" + String(page).padStart(2, "0") + ".html";
    check(name, html => {
      if (/<(?:html|head|body|base|script|iframe|object|embed|style|link|meta)\b|\s(?:on\w+|srcset|formaction)\s*=/i.test(html))
        errors.add(name + " must be a slide fragment with app-managed navigation");
      if (!/<(?:h[1-6]|figure|img|svg)\b/i.test(html)) errors.add(name + " needs a heading or visual");
      verifyAssets(html, root, errors, name);
    });
  }
  const slides = scopedPath(root, "slides");
  const count = readdirSync(slides).filter(name => /^\d+\.html$/.test(name)).length;
  if (count !== args.pages) errors.add("Expected " + args.pages + " slide files, found " + count);
  return {ok:errors.size === 0, pages:count, errors:[...errors].slice(0, 30)};
}

function extract(args) {
  const root = project(args.projectPath);
  const source = scopedPath(workspace, args.pptxPath);
  const reference = scopedPath(workspace, "reference");
  if (!within(reference, source) || extname(source).toLowerCase() !== ".pptx")
    throw new Error("Choose a .pptx file from this topic's reference folder");
  const output = mkdtempSync(join(dirname(root), "pptx-"));
  try {
    const result = extractPptx(source, output);
    return {extractedJson:result.extractedJson, assets:join(output, "assets"),
      slides:result.slideCount, images:result.totalImages};
  } catch (error) {
    rmSync(output, {recursive:true, force:true});
    throw error;
  }
}

function send(id, result, error) {
  process.stdout.write(JSON.stringify({jsonrpc:"2.0", id, ...(error ? {error} : {result})}) + "\n");
}

const protocols = new Set(["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]);
createInterface({input:process.stdin, crlfDelay:Infinity}).on("line", line => {
  let request;
  try { request = JSON.parse(line); }
  catch { return send(null, undefined, {code:-32700, message:"Invalid JSON"}); }
  if (request?.id == null) return;
  const {id, method, params} = request;
  if (method === "initialize") return send(id, {
    protocolVersion:protocols.has(params?.protocolVersion) ? params.protocolVersion : "2025-03-26",
    serverInfo:{name:"study-frontend-slides", version:"1.0.0"}, capabilities:{tools:{}},
  });
  if (method === "ping") return send(id, {});
  if (method === "tools/list") return send(id, {tools:Object.entries(operations).map(
    ([name, {description, inputSchema}]) => ({name, description, inputSchema}))});
  if (method !== "tools/call") return send(id, undefined, {code:-32601, message:"Unknown method"});
  const name = params?.name;
  if (!Object.hasOwn(operations, name)) return send(id, undefined, {code:-32602, message:"Unknown presentation tool"});
  try {
    const data = operations[name].run(params.arguments || {});
    send(id, {content:[{type:"text", text:JSON.stringify(data)}]});
  } catch (error) {
    send(id, {isError:true, content:[{type:"text", text:error.message}]});
  }
});
