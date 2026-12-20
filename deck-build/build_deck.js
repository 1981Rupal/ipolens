// IPOLens · AUreka Round 3 submission deck. Run: node build_deck.js
const pptxgen = require("pptxgenjs");
const React = require("react");
const ReactDOMServer = require("react-dom/server");
const sharp = require("sharp");
const fa = require("react-icons/fa6");
const path = require("path");
const { applyTheme } = require(process.env.PPTX_SKILL + "/scripts/apply_theme.js");

const LINKS = {
  repo: process.env.REPO_URL || "github.com/1981Rupal/ipolens",
  demo: process.env.DEMO_URL || "ipolens-platform.vercel.app",
  evals: "github.com/1981Rupal/ipolens/tree/main/reports",
  video: process.env.VIDEO_URL || "",
};
const SHOT = f => path.join(__dirname, "shots", f);

const THEME = {
  name: "IPOLens AU", headFontFace: "Calibri", bodyFontFace: "Calibri",
  colors: { dk1: "1D1720", lt1: "FFFFFF", dk2: "6D276D", lt2: "FCEFEA", accent1: "6D276D", accent2: "C84318",
            accent3: "1D7A56", accent4: "FFB38F", accent5: "8A3D8A", accent6: "A15C00", hlink: "C84318", folHlink: "8A3D8A" },
};
const H = { purple: "6D276D", terra: "C84318", peach: "FCEFEA", ink: "1D1720", mute: "6B6370", line: "EADFE6", green: "1D7A56",
            greenbg: "E3F4EC", amberbg: "FFF1D6", dark: "151515", peachlt: "FFB38F", white: "FFFFFF", lilac: "F3E6F3" };

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "IPOLens · AUreka UC2 · Round 3";
pres.author = "Rupal's Team";
const C = pres.SchemeColor;

async function icon(Icon, hex, size = 256) {
  const svg = ReactDOMServer.renderToStaticMarkup(React.createElement(Icon, { color: "#" + hex, size }));
  const buf = await sharp(Buffer.from(svg)).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}

// ---------------------------------------------------------------- layouts
const FOOT = `IPOLens · Concept for AU SFB · not an official AU product`;
pres.defineSlideMaster({
  title: "DARK", background: { color: H.dark },
  objects: [{ text: { text: FOOT, options: { x: 0.6, y: 7.0, w: 9, h: 0.3, fontSize: 10, color: "9A9A9A", margin: 0 } } }],
  slideNumber: { x: 12.3, y: 7.0, w: 0.6, h: 0.3, color: "8C8C8C", fontSize: 10, align: "right" },
});
pres.defineSlideMaster({
  title: "CONTENT", background: { color: H.white },
  objects: [
    { placeholder: { options: { name: "kicker", type: "body", x: 0.6, y: 0.35, w: 12.1, h: 0.35, fontSize: 12, bold: true, color: H.terra, charSpacing: 3, margin: 0 }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.7, w: 12.1, h: 0.95, fontSize: 32, bold: true, color: H.purple, margin: 0, valign: "top", align: "left" }, text: "" } },
    { text: { text: FOOT, options: { x: 0.6, y: 7.0, w: 9, h: 0.3, fontSize: 10, color: "8C8C8C", margin: 0 } } },
  ],
  slideNumber: { x: 12.3, y: 7.0, w: 0.6, h: 0.3, color: "8C8C8C", fontSize: 10, align: "right" },
});

function content(section, kicker, title) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(kicker.toUpperCase(), { placeholder: "kicker" });
  s.addText(title, { placeholder: "title" });
  return s;
}
function card(s, x, y, w, h, fill, name, opts = {}) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.12, fill: { color: fill }, line: { color: opts.line || fill, width: 1 },
    shadow: opts.shadow ? { type: "outer", color: "000000", opacity: 0.08, blur: 6, offset: 2, angle: 90 } : undefined, objectName: name });
}
function text(s, t, o) { s.addText(t, Object.assign({ isTextBox: true, margin: 0, color: H.ink, fontSize: 14, valign: "top" }, o)); }

(async () => {
  const I = {
    file: await icon(fa.FaFilePdf, H.terra), robot: await icon(fa.FaRobot, H.terra), code: await icon(fa.FaCode, H.green),
    user: await icon(fa.FaUserCheck, H.purple), shield: await icon(fa.FaShieldHalved, H.purple), scale: await icon(fa.FaScaleBalanced, H.purple),
    link: await icon(fa.FaLink, H.terra), table: await icon(fa.FaTableCells, H.green), file2: await icon(fa.FaFileWord, H.purple),
    clock: await icon(fa.FaClockRotateLeft, H.purple), lock: await icon(fa.FaLock, H.purple), eye: await icon(fa.FaEye, H.terra),
    check: await icon(fa.FaCircleCheck, H.green), cloud: await icon(fa.FaServer, H.purple), mask: await icon(fa.FaUserSecret, H.purple),
    chain: await icon(fa.FaLink, H.purple), git: await icon(fa.FaGithub, H.white), globe: await icon(fa.FaGlobe, H.white),
    hf: await icon(fa.FaFlask, H.white), mag: await icon(fa.FaMagnifyingGlass, H.peachlt), warn: await icon(fa.FaTriangleExclamation, H.terra),
    gear: await icon(fa.FaGears, H.green), list: await icon(fa.FaListCheck, H.purple), people: await icon(fa.FaUsers, H.purple),
  };

  // ================================================================ 1 · title
  pres.addSection({ title: "Opening" });
  let s = pres.addSlide({ masterName: "DARK", sectionTitle: "Opening" });
  text(s, "AUREKA · AU SMALL FINANCE BANK · USE CASE 2 · ROUND 3", { x: 0.7, y: 0.6, w: 9, h: 0.35, fontSize: 13, bold: true, color: H.peachlt, charSpacing: 3 });
  s.addText([{ text: "IPO", options: { color: H.white } }, { text: "Lens", options: { color: H.peachlt } }],
    { isTextBox: true, x: 0.7, y: 1.3, w: 8, h: 1.5, fontSize: 88, bold: true, margin: 0, fontFace: "Calibri" });
  text(s, "From a 554-page prospectus to an approved IC note, with every number traced to its page. A production-shaped prototype the bank can pilot on-premise.",
    { x: 0.7, y: 3.0, w: 7.6, h: 1.3, fontSize: 24, bold: true, color: H.white });
  const chips = [["AI reads & writes", H.terra, H.white], ["Code computes & checks", "333333", H.white], ["Humans decide", H.white, H.purple]];
  let cx = 0.7;
  chips.forEach(([t, f, c], i) => {
    const w = [2.3, 2.9, 2.0][i];
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: cx, y: 4.55, w, h: 0.45, rectRadius: 0.22, fill: { color: f }, line: { color: f }, objectName: "chip" + i });
    text(s, t, { x: cx, y: 4.55, w, h: 0.45, fontSize: 14, bold: true, color: c, align: "center", valign: "middle" });
    cx += w + 0.2;
  });
  s.addImage({ data: I.mag, x: 9.3, y: 1.3, w: 3.2, h: 3.2, altText: "Magnifying glass" });
  text(s, "Team", { x: 0.7, y: 5.75, w: 2.5, h: 0.3, fontSize: 12, color: "B5B5B5" });
  text(s, "Rupal's Team · Rupal Sharma", { x: 0.7, y: 6.05, w: 3.5, h: 0.4, fontSize: 15, bold: true, color: H.white });
  text(s, "Code", { x: 4.6, y: 5.75, w: 3.5, h: 0.3, fontSize: 12, color: "B5B5B5" });
  text(s, [{ text: LINKS.repo, options: { hyperlink: { url: "https://" + LINKS.repo }, color: H.peachlt } }], { x: 4.6, y: 6.05, w: 4.2, h: 0.4, fontSize: 15, bold: true });
  text(s, "Live demo", { x: 9.0, y: 5.75, w: 3.5, h: 0.3, fontSize: 12, color: "B5B5B5" });
  text(s, [{ text: LINKS.demo, options: { hyperlink: { url: "https://" + LINKS.demo }, color: H.peachlt } }], { x: 9.0, y: 6.05, w: 3.8, h: 0.4, fontSize: 15, bold: true });
  s.addNotes("IPOLens turns a Red Herring Prospectus into the DCM desk's IPO Working and IC note. In the idea round we showed a browser prototype. For Round 3 we built the real thing: a Python platform with an API, a reviewer workbench, an evidence store, tests and deployment files, running on the Tonbo Imaging RHP.");

  // ================================================================ 2 · problem
  pres.addSection({ title: "Problem and solution" });
  s = content("Problem and solution", "01 · The problem", "Eleven days, a 554-page prospectus, and a note built by hand");
  const tl = [["12 Oct", "Price band"], ["14 Oct", "Anchor book ₹255.36 Cr"], ["15–19 Oct", "Bank must decide and bid"], ["23 Oct", "Listing"]];
  s.addShape(pres.shapes.LINE, { x: 0.9, y: 2.25, w: 11.5, h: 0, line: { color: "D9CCD5", width: 2 }, objectName: "timeline" });
  tl.forEach(([d, l], i) => {
    const x = 0.9 + i * 3.8;
    s.addShape(pres.shapes.OVAL, { x: x - 0.12, y: 2.13, w: 0.24, h: 0.24, fill: { color: i === 2 ? H.terra : H.purple }, line: { color: H.white }, objectName: "dot" + i });
    text(s, d, { x: x - 0.1, y: 2.45, w: 3.4, h: 0.3, fontSize: 14, bold: true, color: i === 2 ? H.terra : H.purple });
    text(s, l, { x: x - 0.1, y: 2.75, w: 3.4, h: 0.3, fontSize: 13, color: H.mute });
  });
  const probs = [["Silent picks", "₹852.18 Cr or ₹852.09 Cr?", "Two sources, two issue sizes. One gets used; nobody records why."],
    ["Lost lineage", "“P/E 78.8×”: from where?", "No trail back to the EPS figure or the page it came from."],
    ["Hidden judgement", "A Q1 loss in a 3-year rule", "Profitable FY24–26, loss in Q1 FY27. Pass or fail is decided in someone's head."],
    ["Stale data", "Which snapshot, when?", "Web figures copied without a retrieval time."]];
  probs.forEach(([tag, h, d], i) => {
    const x = 0.6 + i * 3.08;
    card(s, x, 3.55, 2.88, 2.95, H.white, "problem" + i, { line: "E3B9AA", shadow: true });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: x + 0.25, y: 3.8, w: 1.9, h: 0.38, rectRadius: 0.19, fill: { color: H.peach }, line: { color: H.peach }, objectName: "tag" + i });
    text(s, tag, { x: x + 0.25, y: 3.8, w: 1.9, h: 0.38, fontSize: 12, bold: true, color: H.terra, align: "center", valign: "middle" });
    text(s, h, { x: x + 0.25, y: 4.35, w: 2.4, h: 0.8, fontSize: 17, bold: true });
    text(s, d, { x: x + 0.25, y: 5.2, w: 2.4, h: 1.2, fontSize: 14, color: H.mute });
  });
  s.addNotes("The DCM desk has about a week between the price band and bidding. Four failure modes recur, all with real Tonbo examples: silent picks between sources, numbers without lineage, judgement calls made invisibly, and market data without a retrieval time.");

  // ================================================================ 3 · what we built
  s = content("Problem and solution", "02 · Our answer", "A bank-ready platform, measured on the Tonbo RHP");
  const stats = [["91/91", "fields verified against their RHP page (56/56 critical)"], ["100%", "calculation accuracy vs independent exact arithmetic"],
    ["14/14", "internal RHP tie-outs pass"], ["~2 s", "machine time to a first draft of the Working and IC note"], ["147", "automated tests: accuracy, edge cases, governance, tampering"]];
  stats.forEach(([n, l], i) => {
    const x = 0.6 + i * 2.46;
    card(s, x, 1.95, 2.28, 2.1, i === 1 ? H.greenbg : H.peach, "stat" + i);
    text(s, n, { x: x + 0.2, y: 2.1, w: 1.9, h: 0.9, fontSize: 40, bold: true, color: i === 1 ? H.green : H.purple });
    text(s, l, { x: x + 0.2, y: 3.0, w: 1.95, h: 0.95, fontSize: 13, color: H.ink });
  });
  const steps = [["Idea round", "Static browser prototype on Hugging Face: one page, data in browser memory, no login."],
    ["Round 3 (this build)", "Python engine + REST API + reviewer workbench + append-only evidence store + Excel/Word/PDF outputs + 147 tests + Docker/Kubernetes files."],
    ["Pilot (next)", "Run beside the manual process on live IPOs inside the bank; on-prem LLM; gates measured by the built-in evaluation harness."]];
  steps.forEach(([h, d], i) => {
    const y = 4.4 + i * 0.8;
    s.addShape(pres.shapes.OVAL, { x: 0.6, y: y + 0.05, w: 0.42, h: 0.42, fill: { color: i === 1 ? H.terra : H.purple }, line: { color: H.white }, objectName: "step" + i });
    text(s, String(i + 1), { x: 0.6, y: y + 0.05, w: 0.42, h: 0.42, fontSize: 14, bold: true, color: H.white, align: "center", valign: "middle" });
    text(s, h, { x: 1.2, y: y + 0.08, w: 2.6, h: 0.4, fontSize: 16, bold: true, color: i === 1 ? H.terra : H.purple });
    text(s, d, { x: 3.8, y: y + 0.08, w: 8.9, h: 0.6, fontSize: 14, color: H.ink });
  });
  s.addNotes("Every number on this slide is produced by the evaluation harness in the repository, not typed by hand. The deterministic reader extracts all 91 hand-labelled fields with the right page; calculations are rechecked with exact fractions outside the engine.");

  // ================================================================ 4 · three lanes
  s = content("Problem and solution", "03 · The rule every module follows", "AI reads and writes. Code computes and checks. Humans decide");
  const lanes = [
    [I.robot, "AI reads and writes", H.peach, H.terra, ["Reads routed pages (≈5 of 554) into a strict schema", "Drafts narrative paragraphs", "Never calculates, never applies policy, never recommends", "Every AI number must match a verified fact (number guard)"]],
    [I.code, "Code computes and checks", H.greenbg, H.green, ["A second, deterministic reader for every field", "Verifies each value on its cited page", "60 metrics in exact decimal; 14 tie-outs", "7 policy checks + 3 limits from versioned YAML"]],
    [I.user, "Humans decide", H.lilac, H.purple, ["Resolve exceptions with a reason (audited)", "Judgement calls reserved for reviewers", "Section approvals bound to content", "Recommendation written only by the approver"]]];
  lanes.forEach(([ic, h, bg, col, items], i) => {
    const x = 0.6 + i * 4.1;
    card(s, x, 1.95, 3.9, 4.7, bg, "lane" + i);
    s.addImage({ data: ic, x: x + 0.3, y: 2.2, w: 0.55, h: 0.55, altText: h });
    text(s, h, { x: x + 1.0, y: 2.25, w: 2.8, h: 0.5, fontSize: 18, bold: true, color: col, valign: "middle" });
    s.addText(items.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < items.length - 1 } })),
      { isTextBox: true, x: x + 0.3, y: 3.0, w: 3.4, h: 3.5, fontSize: 15, color: H.ink, paraSpaceAfter: 8, margin: 0, valign: "top" });
  });
  s.addNotes("This rule is enforced in code, not just stated. The LLM appears in exactly two places, extraction and narrative, and both are checked by code before any person sees them.");

  // ================================================================ 5 · key features
  pres.addSection({ title: "Features and architecture" });
  s = content("Features and architecture", "04 · Key features", "Every task in the problem statement, tested on two IPOs");
  const feats = [
    [I.file, "Ingestion (Task 1)", "Checksum, type, version, owner, confidentiality; printed-page mapping; OCR path; time-stamped snapshots with staleness checks."],
    [I.eye, "Extraction with citations (Task 2)", "Value, unit, period, page, verbatim excerpt, confidence score and status. Missing fields are flagged, never filled."],
    [I.warn, "Source hierarchy and exceptions (Task 3)", "Conflicts lock the field; a reviewer chooses with a reason. Exception report covers missing, conflicting, stale, unsupported, breaches."],
    [I.scale, "Calculations and policy (Task 4)", "Formula, inputs and lineage on every metric; ÷0, negative denominators and non-comparable periods flagged; 6 policy outcomes."],
    [I.table, "IPO Working and IC note (Task 5)", "Excel with live, named formulas; Word and PDF note with every line labelled Fact, Calc, System, AI or Human."],
    [I.clock, "Review, versions, audit (Task 6)", "Event-sourced versions and diffs; maker-checker; hash-chained, append-only audit; masking by role."]];
  feats.forEach(([ic, h, d], i) => {
    const col = i % 3, row = Math.floor(i / 3), x = 0.6 + col * 4.1, y = 1.95 + row * 2.45;
    card(s, x, y, 3.9, 2.25, H.white, "feat" + i, { line: H.line, shadow: true });
    s.addShape(pres.shapes.OVAL, { x: x + 0.25, y: y + 0.25, w: 0.6, h: 0.6, fill: { color: H.peach }, line: { color: H.peach }, objectName: "featic" + i });
    s.addImage({ data: ic, x: x + 0.38, y: y + 0.38, w: 0.34, h: 0.34, altText: h });
    text(s, h, { x: x + 1.0, y: y + 0.28, w: 2.75, h: 0.6, fontSize: 16, bold: true, color: H.purple, valign: "middle" });
    text(s, d, { x: x + 0.25, y: y + 1.0, w: 3.45, h: 1.15, fontSize: 13, color: H.ink });
  });
  s.addNotes("Each feature maps to one task in the problem statement; the README has a table that points to the exact source file for each.");

  // ================================================================ 6 · architecture
  s = content("Features and architecture", "05 · System architecture", "Inside the bank's perimeter, with one swappable LLM");
  card(s, 0.6, 1.85, 12.1, 4.95, "FBF8FA", "perimeter", { line: "C9A8C9" });
  text(s, "INSIDE THE BANK PERIMETER · RBAC · PII MASKING · DEFAULT-DENY EGRESS", { x: 0.85, y: 1.95, w: 11, h: 0.3, fontSize: 11, bold: true, color: H.purple, charSpacing: 2 });
  const mods = [["M1 Ingest", "checksum · page labels · OCR · BM25 router", H.greenbg, H.green],
    ["M2 Read", "code reader + LLM reader → consensus", H.peach, H.terra],
    ["M3 Validate", "excerpt on page · value in excerpt · context checks", H.greenbg, H.green],
    ["M4 Calculate", "60 metrics · 14 tie-outs · exact decimal", H.greenbg, H.green],
    ["M5 Policy", "7 checks · 3 limits · conclusion gate", H.greenbg, H.green],
    ["M6 Draft", "Excel · Word · PDF · number guard", H.peach, H.terra],
    ["M7 Review", "exceptions · approvals · maker-checker", H.lilac, H.purple]];
  mods.forEach(([h, d, bg, col], i) => {
    const x = 0.85 + i * 1.7;
    card(s, x, 2.45, 1.55, 2.2, bg, "mod" + i);
    text(s, h, { x: x + 0.1, y: 2.55, w: 1.35, h: 0.6, fontSize: 15, bold: true, color: col });
    text(s, d, { x: x + 0.1, y: 3.2, w: 1.35, h: 1.35, fontSize: 11, color: H.ink });
    if (i < mods.length - 1) s.addShape(pres.shapes.RIGHT_ARROW, { x: x + 1.555, y: 3.4, w: 0.14, h: 0.25, fill: { color: "9C8A98" }, line: { color: "9C8A98" }, objectName: "arrow" + i });
  });
  const base = [["Config registry (versioned YAML, hashed)", "fields · metrics · tie-outs · policy · sources · roles: a new IPO or policy needs no code change", H.lilac, H.purple],
    ["Evidence store (append-only, hash-chained)", "documents by sha256 · immutable extraction · decisions · version snapshots · audit events", H.greenbg, H.green]];
  base.forEach(([h, d, bg, col], i) => {
    const x = 0.85 + i * 5.85;
    card(s, x, 4.9, 5.65, 1.1, bg, "base" + i);
    text(s, h, { x: x + 0.2, y: 4.98, w: 5.3, h: 0.35, fontSize: 14, bold: true, color: col });
    text(s, d, { x: x + 0.2, y: 5.35, w: 5.3, h: 0.6, fontSize: 12, color: H.ink });
  });
  text(s, "Corrections are appended decisions → every version is recomputed from the untouched extraction, so any version can be rebuilt bit for bit.",
    { x: 0.85, y: 6.2, w: 11.6, h: 0.45, fontSize: 13, italic: true, color: H.purple });
  s.addNotes("Green modules are deterministic code, peach modules use AI under code checks, lilac is human. Two shared stores underneath: a versioned configuration registry and an append-only evidence store.");

  // ================================================================ 7 · implementation
  s = content("Features and architecture", "06 · Implementation", "Open-source stack the bank can run, audit and maintain");
  const rows = [["Layer", "Technology", "Why"],
    ["PDF reading", "PyMuPDF · Tesseract OCR (in the container)", "Fast text + typography; scanned pages handled"],
    ["Routing", "BM25 + exact-phrase boosts", "Deterministic, no model, works air-gapped"],
    ["LLM adapter", "Ollama / vLLM (on-prem) · OpenAI-compatible · Gemini", "One interface; on-prem by default; prompt cache"],
    ["Engine", "Python 3.12 · safe AST formulas · exact Decimal", "No eval(); same formulas become Excel formulas"],
    ["API and UI", "FastAPI · vanilla-JS workbench (no CDN)", "Thin API; UI runs inside a closed network"],
    ["Store", "SQLAlchemy: SQLite (laptop) / PostgreSQL (bank)", "Append-only triggers on both; hash-chained audit"],
    ["Outputs", "openpyxl · python-docx · PyMuPDF Story (PDF)", "Standard Excel, Word and PDF from one note model"],
    ["Deploy", "Docker · docker-compose · Kubernetes · Vercel demo", "Non-root, read-only FS, default-deny egress"]];
  s.addTable(rows.map((r, i) => r.map(c => ({ text: c, options: i === 0 ? { bold: true, color: H.white, fill: { color: H.purple } } : { color: H.ink } }))),
    { x: 0.6, y: 1.9, w: 8.4, colW: [1.6, 3.6, 3.2], fontSize: 12, border: { type: "solid", color: H.line, pt: 1 }, rowH: 0.48, valign: "middle", margin: 0.06 });
  const facts = [["≈5,400", "lines of Python and JavaScript (+630 of tests)"], ["9", "YAML files hold every IPO and policy setting"], ["11", "documents: architecture, security, evaluation, ADRs"], ["0", "external calls needed (LLM optional)"]];
  facts.forEach(([n, l], i) => {
    const y = 1.9 + i * 1.18;
    card(s, 9.4, y, 3.3, 1.02, i === 3 ? H.greenbg : H.peach, "fact" + i);
    text(s, n, { x: 9.6, y: y + 0.12, w: 1.4, h: 0.75, fontSize: 30, bold: true, color: i === 3 ? H.green : H.purple, valign: "middle" });
    text(s, l, { x: 11.0, y: y + 0.12, w: 1.6, h: 0.78, fontSize: 12, color: H.ink, valign: "middle" });
  });
  s.addNotes("Everything is open source and boring on purpose: a bank's IT team can read it. The only optional external dependency is the LLM, and the default is a self-hosted model.");

  // ================================================================ 8 · innovation: two readers
  pres.addSection({ title: "Innovations" });
  s = content("Innovations", "07 · Innovation 1", "Two independent readers: four eyes for machines");
  const flow = [["Code reader", "table rows by label and column, header-period and unit checks, regexes with “mentions agree”", H.greenbg, H.green],
    ["LLM reader", "routed pages only, PII masked, strict JSON schema, cached by prompt hash", H.peach, H.terra]];
  flow.forEach(([h, d, bg, col], i) => {
    const y = 2.0 + i * 1.55;
    card(s, 0.6, y, 3.6, 1.35, bg, "reader" + i);
    text(s, h, { x: 0.8, y: y + 0.12, w: 3.2, h: 0.4, fontSize: 17, bold: true, color: col });
    text(s, d, { x: 0.8, y: y + 0.55, w: 3.25, h: 0.75, fontSize: 12, color: H.ink });
    s.addShape(pres.shapes.RIGHT_ARROW, { x: 4.3, y: y + 0.5, w: 0.5, h: 0.35, fill: { color: "9C8A98" }, line: { color: "9C8A98" }, objectName: "rarrow" + i });
  });
  const outs = [["Agree", "one value, high confidence (evidence still checked)", H.greenbg, H.green],
    ["Only one found it", "value kept, sent to review", H.amberbg, "A15C00"],
    ["Disagree", "field locked; a reviewer chooses with a reason", "FDE7E4", "B42318"]];
  outs.forEach(([h, d, bg, col], i) => {
    const y = 2.0 + i * 1.03;
    card(s, 4.95, y, 3.3, 0.88, bg, "out" + i);
    text(s, h, { x: 5.1, y: y + 0.08, w: 3.0, h: 0.35, fontSize: 15, bold: true, color: col });
    text(s, d, { x: 5.1, y: y + 0.43, w: 3.05, h: 0.4, fontSize: 12, color: H.ink });
  });
  card(s, 8.6, 1.95, 4.1, 3.15, H.white, "measured", { line: H.line, shadow: true });
  text(s, "Measured on Tonbo, on-prem 4B model on a laptop", { x: 8.8, y: 2.1, w: 3.7, h: 0.5, fontSize: 13, bold: true, color: H.purple });
  const m = [["96.4%", "critical values right, LLM alone"], ["30%", "of LLM excerpts were verbatim"], ["0", "values picked silently: disagreements go to a person"]];
  m.forEach(([n, l], i) => {
    text(s, n, { x: 8.8, y: 2.7 + i * 0.78, w: 1.5, h: 0.6, fontSize: 26, bold: true, color: i === 1 ? H.terra : H.green, valign: "middle" });
    text(s, l, { x: 10.35, y: 2.7 + i * 0.78, w: 2.25, h: 0.6, fontSize: 12, color: H.ink, valign: "middle" });
  });
  card(s, 0.6, 5.35, 12.1, 1.3, H.lilac, "finding");
  text(s, "Finding: in an earlier run, changing one sentence of the prompt cost the model 5 points (PBT from the wrong row, an invented share count). Both errors were caught by the evidence check and by disagreement with the code reader, so prompts are versioned configuration that model validation must cover.",
    { x: 0.85, y: 5.5, w: 11.6, h: 1.05, fontSize: 14, color: H.ink });
  s.addNotes("A single LLM produces plausible but unverifiable values. Our model alone was good at values but poor at quoting. Together with the code reader we get exact evidence and a second opinion, and the four fields the model could not confirm go to a person.");

  // ================================================================ 9 · innovation: RHP checks itself
  s = content("Innovations", "08 · Innovation 2", "Evidence on the page, and an RHP that checks itself");
  const ties = [["Revenue + other income = total income", "4 periods"], ["Equity + liabilities = total assets", "4 periods"], ["Diluted EPS × shares ≈ PAT", "FY26, within 2%"],
    ["Computed RoE = RoNW stated in the RHP", "9.754% vs 9.75%"], ["Mean of 5 peer P/Es = industry P/E stated", "81.62×"], ["Lowest peer P/E = RHP's lowest", "45.70×"],
    ["Anchor filing price = cap price", "₹699.9975 vs ₹700"], ["Pre-offer = post-offer shares (pure OFS)", "5,72,82,100"]];
  ties.forEach(([t, v], i) => {
    const y = 1.95 + i * 0.58;
    s.addImage({ data: I.check, x: 0.6, y: y + 0.08, w: 0.3, h: 0.3, altText: "pass" });
    text(s, t, { x: 1.05, y, w: 4.5, h: 0.46, fontSize: 14, color: H.ink, valign: "middle" });
    text(s, v, { x: 5.55, y, w: 1.75, h: 0.46, fontSize: 13, bold: true, color: H.green, valign: "middle" });
  });
  text(s, "14 of 14 tie-outs pass on Tonbo. A failed tie-out sends its fields back to review.", { x: 0.6, y: 6.6, w: 6.8, h: 0.35, fontSize: 12, italic: true, color: H.mute });
  card(s, 7.7, 1.95, 5.0, 3.0, "FDF3F0", "conflict", { line: "E3B9AA" });
  text(s, "Exception CNF-ISSUE_SIZE · conflicting value", { x: 7.95, y: 2.1, w: 4.6, h: 0.35, fontSize: 13, bold: true, color: H.terra });
  text(s, [{ text: "RHP: 1,21,74,046 × ₹700", options: { breakLine: true } }, { text: "Broker snapshot (tier 5)" }], { x: 7.95, y: 2.55, w: 3.1, h: 0.8, fontSize: 15, color: H.ink });
  text(s, [{ text: "₹852.18 Cr", options: { bold: true, breakLine: true } }, { text: "₹852.09 Cr", options: { bold: true } }], { x: 11.0, y: 2.55, w: 1.55, h: 0.8, fontSize: 15, color: H.ink, align: "right" });
  text(s, "Field locked. The source hierarchy is shown, never applied silently; the reviewer's choice, reason and time are logged.", { x: 7.95, y: 3.5, w: 4.6, h: 0.75, fontSize: 13, color: "B42318" });
  text(s, "Explained by code: the ₹0.09 Cr gap = 14,000 employee shares × ₹65 discount.", { x: 7.95, y: 4.25, w: 4.6, h: 0.6, fontSize: 13, bold: true, color: H.green });
  card(s, 7.7, 5.15, 5.0, 1.5, H.greenbg, "verify");
  text(s, "A value is verified only if its verbatim excerpt is on the cited page of the checksummed document and the value is inside it. A hallucinated number cannot become verified (tested).",
    { x: 7.95, y: 5.27, w: 4.55, h: 1.3, fontSize: 13, color: H.ink });
  s.addNotes("Tie-outs are arithmetic identities inside the RHP. They catch extraction errors without any ground truth. The conflict on the right is the demo moment: the system refuses to pick, explains the gap, and asks a person.");

  // ================================================================ 10 · demo walkthrough
  pres.addSection({ title: "Demo" });
  s = content("Demo", "09 · Solution walkthrough", "Run, review, decide: the reviewer sees exceptions first");
  s.addImage({ path: SHOT("exceptions.png"), x: 4.75, y: 1.85, w: 7.95, h: 4.97, altText: "Exceptions queue after a run" });
  const walk = [["Analyst runs the appraisal", "First draft in seconds: 91/91 verified, conclusion withheld."], ["Exceptions first", "Conflict, missing CME inputs, policy judgement, unmapped clauses."],
    ["Every decision needs a reason", "Written to the hash-chained audit trail; a new version is generated."], ["Reviewer judges, approves sections", "Approval binds to the section's fingerprint."],
    ["Approver writes the recommendation", "Maker-checker: no one who prepared or reviewed the cycle can approve it; the amount must equal the tested amount."]];
  walk.forEach(([h, d], i) => {
    const y = 1.9 + i * 0.98;
    s.addShape(pres.shapes.OVAL, { x: 0.6, y: y + 0.02, w: 0.4, h: 0.4, fill: { color: H.terra }, line: { color: H.white }, objectName: "w" + i });
    text(s, String(i + 1), { x: 0.6, y: y + 0.02, w: 0.4, h: 0.4, fontSize: 13, bold: true, color: H.white, align: "center", valign: "middle" });
    text(s, h, { x: 1.15, y, w: 3.4, h: 0.35, fontSize: 15, bold: true, color: H.purple });
    text(s, d, { x: 1.15, y: y + 0.36, w: 3.4, h: 0.55, fontSize: 12, color: H.ink });
  });
  s.addNotes("This is the live workbench after a run. KPIs on top; the exception queue is sorted by severity, and every exception carries only the actions that are allowed for its type.");

  // ================================================================ 11 · evidence viewer
  s = content("Demo", "10 · Click any number", "Every value opens on its real RHP page, highlighted");
  s.addImage({ path: SHOT("evidence.png"), x: 0.6, y: 1.85, w: 7.95, h: 4.97, altText: "Evidence viewer for revenue FY26" });
  const ev = [[I.file, "The real page", "Rendered from the registered PDF on the server; the value is boxed using its excerpt."],
    [I.list, "The checks", "Excerpt on page, value in excerpt, text layer, table header confirms the period columns, unit is ₹ million."],
    [I.link, "The lineage", "Each metric lists its inputs and their pages; the Excel Working and lineage.json carry the same trail."]];
  ev.forEach(([ic, h, d], i) => {
    const y = 1.9 + i * 1.68;
    card(s, 8.85, y, 3.85, 1.5, H.peach, "ev" + i);
    s.addImage({ data: ic, x: 9.05, y: y + 0.18, w: 0.36, h: 0.36, altText: h });
    text(s, h, { x: 9.55, y: y + 0.15, w: 3.0, h: 0.42, fontSize: 16, bold: true, color: H.purple, valign: "middle" });
    text(s, d, { x: 9.05, y: y + 0.62, w: 3.5, h: 0.85, fontSize: 12, color: H.ink });
  });
  s.addNotes("Traceability is one click: revenue FY26 opens RHP page 89 with 3,626.48 boxed, beside the stored excerpt and the checks that passed.");

  // ================================================================ 12 · note and audit
  s = content("Demo", "11 · Outputs and audit", "An approved IC note, and a history nobody can rewrite");
  s.addImage({ path: SHOT("note_reco.png"), x: 0.6, y: 1.85, w: 6.0, h: 3.75, altText: "Approved IC note with exception register and recommendation" });
  s.addImage({ path: SHOT("audit.png"), x: 6.7, y: 1.85, w: 6.0, h: 3.75, altText: "Audit trail with intact hash chain and versions" });
  const capt = [["IC note", "Every line labelled Fact / Calc / System / AI / Human; decisions and reasons in the register; recommendation written by the approver."],
    ["Audit & versions", "22 versions, 52 hash-chained events, chain intact; any two versions can be diffed."]];
  capt.forEach(([h, d], i) => {
    const x = 0.6 + i * 6.1;
    text(s, h, { x, y: 5.75, w: 6.0, h: 0.35, fontSize: 15, bold: true, color: H.purple });
    text(s, d, { x, y: 6.1, w: 5.9, h: 0.75, fontSize: 12, color: H.ink });
  });
  s.addNotes("Outputs: Excel Working with live named formulas, Word and PDF IC note, exception CSV, audit CSV/JSON and lineage JSON, all generated from one version snapshot whose hash is in the audit trail.");

  // ================================================================ 13 · results
  pres.addSection({ title: "Results" });
  s = content("Results", "12 · Performance metrics", "Every acceptance indicator measured by the harness in the repo");
  s.addChart(pres.charts.BAR, [
    { name: "Code reader", labels: ["Critical fields correct", "Evidence verbatim on page", "Verified with no human touch"], values: [100, 100, 100] },
    { name: "On-prem LLM only", labels: ["Critical fields correct", "Evidence verbatim on page", "Verified with no human touch"], values: [96.4, 29.7, 29.7] },
    { name: "Code + LLM", labels: ["Critical fields correct", "Evidence verbatim on page", "Verified with no human touch"], values: [98.2, 98.9, 94.5] }],
    { x: 0.6, y: 1.85, w: 6.6, h: 4.9, barDir: "col", barGrouping: "clustered", chartColors: [H.green, H.terra, H.purple],
      showValue: true, dataLabelPosition: "outEnd", dataLabelFontSize: 11, dataLabelFormatCode: "General", dataLabelColor: "333333", dataLabelFontFace: "+mn-lt",
      valAxisMaxVal: 110, valAxisMinVal: 0, valAxisHidden: true, valGridLine: { style: "none" }, catGridLine: { style: "none" },
      catAxisLabelColor: "555555", catAxisLabelFontSize: 11, catAxisLabelFontFace: "+mn-lt", showLegend: true, legendPos: "b", legendFontSize: 11, legendFontFace: "+mn-lt",
      showTitle: true, title: "Tonbo RHP, % of fields", titleFontSize: 13, titleColor: H.purple, titleFontFace: "+mn-lt" });
  const sc = [["Evaluation area (weight)", "Target", "Measured"],
    ["Extraction accuracy (20%)", "≥95% mandatory", "100% (56/56); 2nd RHP 100% with AI"], ["Numerical accuracy (20%)", "100%", "100% (13 + 23 checks)"],
    ["Source traceability (15%)", "100% linked", "100% verbatim on page"], ["Policy compliance (15%)", "all limits tested", "7 checks + 3 limits; gaps raised"],
    ["Output completeness (10%)", "≥90% sections", "100% (11/11)"], ["Productivity (10%)", "≥60% faster", "~2 s machine draft; desk time to be measured in a pilot"],
    ["Usability, auditability (10%)", "correct, approve, regenerate", "all, with diffs and hash chain"]];
  s.addTable(sc.map((r, i) => r.map((c, j) => ({ text: c, options: i === 0 ? { bold: true, color: H.white, fill: { color: H.purple } } : { color: j === 2 ? H.green : H.ink, bold: j === 2 } }))),
    { x: 7.5, y: 1.9, w: 5.2, colW: [2.0, 1.45, 1.75], fontSize: 11, border: { type: "solid", color: H.line, pt: 1 }, rowH: 0.56, valign: "middle", margin: 0.05 });
  s.addNotes("Left: the three reader configurations on Tonbo. Right: the problem statement's evaluation table with what we measured. Productivity is stated honestly: we measure machine time; the 60% desk-time target is what the pilot must prove. On a second RHP, Encube Ethicals, the code reader alone got 58 of 86 values right and the rest it reported as missing; with live Gemini as the second reader all 86 were right in both runs. No run on either RHP published a wrong value.");

  // ================================================================ 14 · governance
  s = content("Results", "13 · Bank-grade by design", "Security, risk and compliance built into the platform");
  const gov = [[I.cloud, "Stays in the bank", "Runs on premise; self-hosted LLM by default; Kubernetes default-deny egress; UI loads nothing from the internet."],
    [I.mask, "What a model may see", "Egress guard by confidentiality: external models see public RHP text only; policy and CME data never reach any model; PII masked."],
    [I.people, "Maker-checker", "Roles and clearances; judgement calls need a reviewer; the approver cannot have touched the cycle."],
    [I.chain, "Tamper-evident", "Append-only tables enforced by database triggers; hash-chained audit. A test edits a row as a DBA and the chain pinpoints it."],
    [I.shield, "Prompt-injection resistant", "The document is untrusted data; a model answer only counts if its excerpt is found on the page (tested)."],
    [I.gear, "Reproducible", "Pure recomputation, pinned decimal context, prompt cache and config hash on every output."]];
  gov.forEach(([ic, h, d], i) => {
    const col = i % 2, row = Math.floor(i / 2), x = 0.6 + col * 6.1, y = 1.9 + row * 1.6;
    card(s, x, y, 5.9, 1.42, i % 3 === 0 ? H.lilac : H.white, "gov" + i, { line: H.line });
    s.addImage({ data: ic, x: x + 0.25, y: y + 0.25, w: 0.45, h: 0.45, altText: h });
    text(s, h, { x: x + 0.9, y: y + 0.18, w: 4.8, h: 0.4, fontSize: 16, bold: true, color: H.purple });
    text(s, d, { x: x + 0.9, y: y + 0.58, w: 4.85, h: 0.8, fontSize: 12, color: H.ink });
  });
  s.addNotes("Aligned with DPDP data minimisation and RBI expectations on IT governance, outsourcing and model risk; to be confirmed with AU's compliance teams. Details in docs/SECURITY_AND_COMPLIANCE.md.");

  // ================================================================ 15 · impact and path
  pres.addSection({ title: "Impact and next steps" });
  s = content("Impact and next steps", "14 · Impact and path to production", "From proof of concept to every IPO, gate by gate");
  const ph = [["Built", "Round 3 platform", "91/91 fields · 100% maths · 147 tests · public demo", H.peach, H.terra],
    ["Pilot", "Beside the DCM desk", "live IPOs, on-prem LLM, bank IdP · gate: ≥95% fields, 100% maths, reviewer sign-off", H.greenbg, H.green],
    ["Scale", "All Mainboard and SME IPOs", "config-only onboarding · gate: ≥60% faster first draft", H.lilac, H.purple]];
  ph.forEach(([tag, h, d, bg, col], i) => {
    const x = 0.6 + i * 4.1;
    card(s, x, 1.95, 3.9, 2.05, bg, "ph" + i);
    text(s, tag.toUpperCase(), { x: x + 0.25, y: 2.1, w: 3.4, h: 0.3, fontSize: 12, bold: true, color: col, charSpacing: 2 });
    text(s, h, { x: x + 0.25, y: 2.45, w: 3.4, h: 0.45, fontSize: 18, bold: true, color: H.ink });
    text(s, d, { x: x + 0.25, y: 2.95, w: 3.45, h: 0.95, fontSize: 13, color: H.ink });
  });
  const imp = [["Faster first draft", "The Working and IC note exist seconds after upload; analysts start at the exceptions, not at page 1."],
    ["Defensible numbers", "Every figure has a page, a formula and a history the committee and auditors can check."],
    ["Fewer silent risks", "Conflicts, stale data, stub losses and unmapped policy clauses surface as exceptions with owners."]];
  imp.forEach(([h, d], i) => {
    const x = 0.6 + i * 4.1;
    text(s, h, { x, y: 4.3, w: 3.9, h: 0.4, fontSize: 16, bold: true, color: H.purple });
    text(s, d, { x, y: 4.7, w: 3.85, h: 0.9, fontSize: 13, color: H.ink });
  });
  card(s, 0.6, 5.75, 12.1, 0.95, "F4F1F3", "limits");
  text(s, "Honest limits: two labelled IPOs so far. On the second, the code reader alone read two-thirds of the values (none wrong) and the AI reader the rest, for a person to confirm. Bank policy clause numbers are placeholders the system flags, and desk-time savings need the pilot.",
    { x: 0.85, y: 5.85, w: 11.6, h: 0.8, fontSize: 13, color: H.ink });
  s.addNotes("We are explicit about what is proven and what is not. The next proof points are more RHPs, including a bank or NBFC, each of which needs only configuration and an answer set.");

  // ================================================================ 16 · close
  s = pres.addSlide({ masterName: "DARK", sectionTitle: "Impact and next steps" });
  text(s, "IPOLENS · AUREKA UC2", { x: 0.7, y: 0.6, w: 6, h: 0.35, fontSize: 13, bold: true, color: H.peachlt, charSpacing: 3 });
  text(s, "Faster first drafts.", { x: 0.7, y: 1.7, w: 10, h: 1.0, fontSize: 54, bold: true, color: H.white });
  text(s, "Every number defensible.", { x: 0.7, y: 2.65, w: 11, h: 1.0, fontSize: 54, bold: true, color: H.peachlt });
  text(s, "AI reads and writes. Code computes and checks. Humans decide.", { x: 0.7, y: 3.75, w: 10, h: 0.5, fontSize: 20, color: "DDDDDD" });
  const ln = [[I.git, "Source code", LINKS.repo], [I.globe, "Live demo (full platform)", LINKS.demo], (LINKS.video ? [I.hf, "Demo video (8 min)", LINKS.video] : [I.hf, "Evaluation scorecards", LINKS.evals])];
  const lx = [0.7, 4.75, 8.4], lw = [3.4, 3.0, 4.3];
  ln.forEach(([ic, h, u], i) => {
    const x = lx[i];
    s.addImage({ data: ic, x, y: 5.0, w: 0.4, h: 0.4, altText: h });
    text(s, h, { x: x + 0.55, y: 4.95, w: lw[i], h: 0.3, fontSize: 12, color: "B5B5B5" });
    text(s, [{ text: u, options: { hyperlink: { url: "https://" + u }, color: H.white } }], { x: x + 0.55, y: 5.25, w: lw[i], h: 0.6, fontSize: 13, bold: true });
  });
  text(s, "Rupal's Team · Rupal Sharma · Thank you, questions welcome", { x: 0.7, y: 6.4, w: 10, h: 0.4, fontSize: 14, color: "B5B5B5" });
  s.addNotes("Close on the two links: the GitHub repository with the full source and documentation, and the live demo running the real platform. Demo logins are on the sign-in page.");

  const out = path.join(__dirname, "IPOLens_AUreka_Round3.pptx");
  await pres.writeFile({ fileName: out });
  await applyTheme(out, THEME);
  console.log("wrote", out);
})().catch(e => { console.error(e); process.exit(1); });
